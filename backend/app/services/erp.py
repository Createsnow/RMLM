"""金蝶单据镜像（只读，不回写金蝶）与开单绑定 / 错绑撤销。

主路径：系统定时从金蝶拉取单据（doc_sync.py），领料单过账后按备注里的申请号自动生成领用行，
使用人直接签收，不需要人工导入。手工录入 / Excel 导入只作应急兜底（接口未通或故障时）。
主数据：物料已接金蝶 WebAPI（master_sync.py）；项目档案的表单待确认。
"""
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

from openpyxl import load_workbook
from sqlalchemy import delete as sql_delete
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..config import settings
from ..errors import BizError
from ..models import ErpDoc, ErpLine, Event, LedgerLine, Material, MaterialCode, Project, ReqItem, Requisition, Todo, User
from ..perms import is_admin, require_perm
from . import requisition as reqsvc
from .common import D, add_todo, close_todos, dict_codes, notify
from .queries import issued_qty, period_closed

DOC_TYPES = {"LL", "AB", "TL", "BF", "TZ"}


class ErpReader(Protocol):
    """金蝶只读接口约定。

    fetch_materials 每行：code, name, spec, unit, category, erp_id, forbidden(bool), modified_at(datetime|None)。
    fetch_docs 每张单据：no, doc_type(LL/AB/TL/BF/TZ), doc_date, posted(bool), remark, ref_doc_no,
        modified_at(datetime|None), lines=[{line_no, material_code, qty, unit_price, project_code, ref_line_no}]。
        since 为空表示全量；否则只要修改时间 >= since 的单据。只返回研发领料（LL）。
    fetch_doc 按单号取一张退料（TL）/ 报废（BF）单，格式同上；没有返回 None。
    """

    def fetch_docs(self, since: datetime | None = None) -> list[dict]: ...
    def fetch_doc(self, bill_no: str, doc_type: str) -> dict | None: ...
    def fetch_projects(self) -> list[dict]: ...
    def fetch_materials(self, since: datetime | None = None) -> list[dict]: ...


def save_doc(db: Session, op: User | None, data: dict, source: str = "MANUAL") -> ErpDoc:
    if op is not None:
        require_perm(op, "erp:manage")
    no = (data.get("no") or "").strip()
    if not no:
        raise BizError("单据号必填")
    if db.scalar(select(ErpDoc.id).where(ErpDoc.no == no)):
        raise BizError(f"单据 {no} 已存在")
    dtype = data.get("doc_type")
    if dtype not in DOC_TYPES:
        raise BizError("单据类型不正确")
    ddate = date.fromisoformat(str(data.get("doc_date") or clock.today()))
    if period_closed(db, ddate):
        raise BizError(f"{ddate:%Y-%m} 已关账，不能再录入该月单据")
    doc = ErpDoc(no=no, doc_type=dtype, doc_date=ddate, posted=bool(data.get("posted")),
                 remark=data.get("remark"), ref_doc_no=data.get("ref_doc_no"), source=source,
                 created_by=op.id if op else None)
    if dtype == "TZ":
        if not doc.ref_doc_no or not db.scalar(select(ErpDoc.id).where(ErpDoc.no == doc.ref_doc_no)):
            raise BizError("调整单必须填写被调整的原单号")
    lines = data.get("lines") or []
    if not lines:
        raise BizError("单据至少一行")
    seen = set()
    for i, ln in enumerate(lines, start=1):
        line_no = int(ln.get("line_no") or i)
        if line_no in seen:
            raise BizError(f"行号 {line_no} 重复")
        seen.add(line_no)
        m = db.scalar(select(Material).where(Material.code == str(ln.get("material_code") or "").strip()))
        if not m:
            raise BizError(f"第 {line_no} 行物料编码不存在：{ln.get('material_code')}")
        q = D(ln.get("qty"))
        if q == 0 or (q < 0 and dtype != "TZ"):
            raise BizError(f"第 {line_no} 行数量不正确")
        price = ln.get("unit_price")
        doc.lines.append(ErpLine(line_no=line_no, material_id=m.id, qty=q, project_code=ln.get("project_code"),
                                 unit_price=D(price) if price not in (None, "") else None,
                                 ref_line_no=int(ln["ref_line_no"]) if ln.get("ref_line_no") else None))
        if price not in (None, "") and dtype in ("LL", "AB"):
            m.unit_price = price  # 同步 ERP 单价
    db.add(doc)
    db.flush()
    after_doc_change(db, doc)
    return doc


def set_posted(db: Session, op: User, doc: ErpDoc, posted: bool) -> ErpDoc:
    require_perm(op, "erp:manage")
    if doc.posted != posted and period_closed(db, doc.doc_date):
        # 关账后该月单据不能再变（同录入、金蝶同步的口径），否则已关账月份冒出新差异
        raise BizError(f"{doc.doc_date:%Y-%m} 已关账，不能再改该月单据的过账状态，请开具调整单")
    doc.posted = posted
    after_doc_change(db, doc)
    return doc


def after_doc_change(db: Session, doc: ErpDoc) -> None:
    if doc.doc_type in ("LL", "AB"):
        for ln in doc.lines:
            for line in list(db.scalars(select(LedgerLine).where(LedgerLine.erp_line_id == ln.id, LedgerLine.level == 1))):
                if doc.posted and not line.signed:
                    add_todo(db, line.holder_id, "SIGN", f"请签收物料 {line.code}", "line", line.id, dedupe=True)


def finance_approve(db: Session, op: User, doc: ErpDoc) -> ErpDoc:
    require_perm(op, "erp:finance_approve")
    if doc.doc_type != "TZ":
        raise BizError("只有调整单需要关账复核员复核")
    doc.finance_approved, doc.finance_by = True, op.id
    close_todos(db, "erpdoc", doc.id)
    return doc


def warehouse_receive(db: Session, op: User, doc: ErpDoc) -> ErpDoc:
    require_perm(op, "wh:receive")
    if doc.doc_type not in ("TL", "BF"):
        raise BizError("只有退料单 / 报废单需要确认实物")
    if not doc.posted:
        raise BizError(f"单据 {doc.no} 在金蝶尚未过账，过账后再确认实物")
    doc.received, doc.received_by, doc.received_at = True, op.id, clock.now()
    return doc


REQ_NO = re.compile(r"REQ-\d{8}-\d{4}")


def suggestions(db: Session) -> list[dict]:
    """自动匹配：领料专员开金蝶单时在备注里写中台申请号，系统按申请号 + 物料给出绑定建议。"""
    out = []
    docs = db.scalars(select(ErpDoc).where(ErpDoc.doc_type.in_(("LL", "AB"))))
    for doc in docs:
        nos = REQ_NO.findall(doc.remark or "")
        if not nos:
            continue
        reqs = list(db.scalars(select(Requisition).where(Requisition.no.in_(nos))))
        for ln in doc.lines:
            if db.scalar(select(LedgerLine.id).where(LedgerLine.erp_line_id == ln.id)):
                continue
            for r in reqs:
                if r.status != "APPROVED":
                    continue  # 待审核、已驳回、已退单、已撤回的申请不能开单，不作为建议
                for it in r.items:
                    if it.material_id != ln.material_id:
                        continue
                    if issued_qty(db, it) >= D(it.qty) or issued_qty(db, it) + D(ln.qty) > issue_limit(it):
                        continue  # 已开够或这张单会超出申请数量：不作为建议
                    out.append({"erp_line_id": ln.id, "erp_doc_no": doc.no, "erp_line_no": ln.line_no,
                                "req_item_id": it.id, "req_no": r.no, "qty": str(ln.qty)})
    return out


AUTO_SOURCES = ("API", "IMPORT")


def issue_limit(item: ReqItem) -> Decimal:
    """申请明细最多可开单的数量：申请数量 ×（1 + 允许超出比例 RMLM_OVER_ISSUE_PCT），默认不允许超出。"""
    return D(D(item.qty) * (1 + Decimal(settings.over_issue_pct) / 100))


def line_bound(db: Session, erp_line_id: int) -> bool:
    return db.scalar(select(LedgerLine.id).where(LedgerLine.erp_line_id == erp_line_id).limit(1)) is not None


def auto_bind(db: Session) -> int:
    """自动生成领用行：金蝶拉来的（或导入的）已过账领料单，备注里写了申请号，
    且该单据行在这些申请里恰好对上一条同物料、审核通过、还没开单的明细，就直接绑定。
    对不上（没写申请号、申请未审核、同物料多条候选）的留给领料专员手工绑定，
    超过 24 小时由每 15 分钟的巡检派"ERP 有单无明细"待办。返回本次绑定的行数。"""
    bound_erp = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
    rows = db.execute(
        select(ErpLine, ErpDoc).join(ErpDoc)
        .where(ErpDoc.doc_type.in_(("LL", "AB")), ErpDoc.posted.is_(True), ErpDoc.source.in_(AUTO_SOURCES),
               ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
        .order_by(ErpDoc.id, ErpLine.line_no)
    ).all()
    n = 0
    for ln, doc in rows:
        nos = REQ_NO.findall(doc.remark or "")
        if not nos:
            continue
        cands = []
        for r in db.scalars(select(Requisition).where(Requisition.no.in_(nos))):
            if r.status != "APPROVED":
                continue
            for it in r.items:
                if it.material_id != ln.material_id:
                    continue
                issued = issued_qty(db, it)
                if issued >= D(it.qty):
                    continue  # 已开够申请数量；分批到货没开够的，下一张单仍可自动绑定
                if issued + D(ln.qty) > issue_limit(it):
                    continue  # 这张单超出申请剩余数量：不自动绑定，24 小时后派"ERP 有单无明细"由领料专员核对
                cands.append(it)
        if len(cands) == 1:
            _bind(db, None, cands[0], ln)
            n += 1
    db.flush()
    return n


def bind(db: Session, op: User, req_item_id: int, erp_line_id: int) -> LedgerLine:
    """领料专员手工绑定：自动匹配不上（备注没写申请号、同一物料有多条候选）时用。"""
    require_perm(op, "issue:bind")
    item = db.get(ReqItem, req_item_id)
    erp = db.get(ErpLine, erp_line_id)
    if not item or not erp:
        raise BizError("申请明细或 ERP 单据行不存在")
    req = item.req
    if req.issue_claimed_by and req.issue_claimed_by != op.id and not is_admin(op):
        claimer = db.get(User, req.issue_claimed_by)
        raise BizError(f"该申请已由 {claimer.name if claimer else '其他专员'} 接单处理中")
    return _bind(db, op, item, erp)


def _bind(db: Session, op: User | None, item: ReqItem, erp: ErpLine) -> LedgerLine:
    """把审核通过的申请明细绑定到金蝶领料单行（一物一行），生成领用行。op 为空表示系统自动绑定。"""
    req = item.req
    if erp.doc.doc_type not in ("LL", "AB"):
        raise BizError("只能绑定领料出库单 / A 转 B 单")
    if erp.material_id != item.material_id:
        raise BizError("ERP 单据行的物料与申请不一致")
    if db.scalar(select(LedgerLine.id).where(LedgerLine.erp_line_id == erp.id)):
        raise BizError("该 ERP 单据行已绑定（一物一行）")
    if req.status == "CANCELLED":
        raise BizError(f"申请 {req.no} 已撤回，不能再开单")
    if req.status == "RETURNED":
        raise BizError(f"申请 {req.no} 已退单，请待申请人修改重提并重新审核后再开单")
    if req.status != "APPROVED":
        raise BizError("申请未经直属上级审核，不能开单")
    issued = issued_qty(db, item)
    if issued >= D(item.qty):
        raise BizError(f"申请 {req.no} 的这项物料已开够申请数量 {D(item.qty)}，不能再绑定")
    rest = issue_limit(item) - issued
    if D(erp.qty) > rest:
        pct = f"（含允许超出 {settings.over_issue_pct}%）" if settings.over_issue_pct else ""
        raise BizError(f"单据行数量 {D(erp.qty)} 超过申请剩余可开数量 {rest}{pct}：请在金蝶核对开单数量，"
                       f"或由申请人补提申请")
    line = reqsvc._new_line(db, op, req, item, qty=erp.qty, erp_line=erp)
    close_todos(db, "erpline", erp.id)
    reqsvc.close_issue_if_done(db, req)
    src_note = "系统自动绑定" if op is None else "手工绑定"
    reqsvc.add_log(
        db,
        req,
        "BIND",
        op,
        note=f"{src_note} {erp.doc.no} 第 {erp.line_no} 行 → {line.code}（数量 {D(erp.qty)}）",
        snapshot={"doc_no": erp.doc.no, "line_no": erp.line_no, "line_code": line.code, "qty": str(D(erp.qty))},
    )
    if erp.doc.posted:
        add_todo(db, line.holder_id, "SIGN", f"请签收物料 {line.code}", "line", line.id)
    return line


def unbind(db: Session, op: User, line_id: int, reason: str = "") -> dict:
    """撤销尚未签收的一级领用行绑定（错绑重配用）。已签收或已发生流转记录的领用行不可撤绑，须走冲销流程。"""
    require_perm(op, "issue:unbind")
    line = db.get(LedgerLine, line_id)
    if not line:
        raise BizError("领用行不存在", 404)
    if line.level != 1:
        raise BizError("只能撤销一级领用行的开单绑定")
    if line.signed:
        raise BizError("该领用行已签收，不能撤销绑定；如登记有误请走冲销流程")
    if line.voided:
        raise BizError("该领用行已作废")
    if db.scalar(select(Event.id).where(Event.line_id == line.id).limit(1)):
        raise BizError("该领用行已有流转记录，不能撤销绑定")
    if db.scalar(select(LedgerLine.id).where(LedgerLine.parent_id == line.id).limit(1)):
        raise BizError("该领用行已拆分，不能撤销绑定")
    doc_no = None
    doc_line_no = None
    if line.erp_line_id:
        eln = db.get(ErpLine, line.erp_line_id)
        if eln:
            doc = eln.doc
            if period_closed(db, doc.doc_date):
                raise BizError(f"关联 ERP 单据 {doc.no} 所在月份 {doc.doc_date:%Y-%m} 已关账，不能撤销绑定")
            doc_no, doc_line_no = doc.no, eln.line_no

    req = db.get(Requisition, line.requisition_id)
    line_code = line.code
    holder_id = line.holder_id
    note_txt = (reason or "").strip()

    close_todos(db, "line", line.id)
    for t in list(db.scalars(select(Todo).where(Todo.ref_type == "line", Todo.ref_id == line.id))):
        if t.wecom_todo_id and t.wecom_todo_state == "CLOSING":
            t.ref_type = None
            t.ref_id = None
        else:
            db.delete(t)
    db.execute(sql_delete(MaterialCode).where(MaterialCode.line_id == line.id))
    db.delete(line)
    db.flush()

    if req:
        doc_desc = f"（{doc_no} 第 {doc_line_no} 行）" if doc_no else ""
        log_note = f"撤销未签收领用行 {line_code}{doc_desc}" + (f"：{note_txt}" if note_txt else "")
        reqsvc.add_log(db, req, "UNBIND", op, note=log_note, snapshot={"line_code": line_code, "doc_no": doc_no})
        if req.status == "APPROVED":
            reqsvc.push_issue(db, req)
        notify(
            db,
            holder_id,
            f"{op.name} 撤销了未签收领用行 {line_code} 的开单绑定" + (f"（{note_txt}）" if note_txt else ""),
            "req",
            req.id,
        )
    return {"ok": True, "line_code": line_code, "req_id": req.id if req else None, "doc_no": doc_no}


# ------------------------------------------------------------------ Excel 导入
def import_docs_xlsx(db: Session, op: User, fileobj) -> int:
    """应急兜底（金蝶接口未通或故障时）。列：单据号 | 类型(LL/AB/TL/BF/TZ) | 日期 | 已过账(是/否) | 备注 | 原单号 | 行号 | 物料编码 | 数量 | 单价 | 项目号 | 原单行号"""
    require_perm(op, "erp:manage")
    ws = load_workbook(fileobj, read_only=True, data_only=True).active
    docs: dict[str, dict] = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or not row[0]:
            continue
        no = str(row[0]).strip()
        d = docs.setdefault(no, {
            "no": no, "doc_type": str(row[1]).strip(),
            "doc_date": (row[2].date().isoformat() if hasattr(row[2], "date") else str(row[2])),
            "posted": str(row[3]).strip() in ("是", "1", "Y", "y", "True", "true"),
            "remark": row[4], "ref_doc_no": row[5], "lines": [],
        })
        d["lines"].append({"line_no": row[6], "material_code": row[7], "qty": row[8], "unit_price": row[9],
                           "project_code": row[10], "ref_line_no": row[11] if len(row) > 11 else None})
    for d in docs.values():
        save_doc(db, op, d, source="IMPORT")
    auto_bind(db)
    return len(docs)


def import_master_xlsx(db: Session, op: User, kind: str, fileobj) -> int:
    """项目：编码|名称|已结项(是/否)；物料：编码|名称|规格|单位|单价|类别"""
    require_perm(op, "master:edit")
    ws = load_workbook(fileobj, read_only=True, data_only=True).active
    rows = ws.iter_rows(values_only=True)
    header = next(rows, None) or ()
    # 兼容新版（编码|名称|已结项）与历史 4 列模板（编码|名称|客户代码|已结项）
    closed_col = 2
    if kind == "project":
        for idx, cell in enumerate(header):
            h = str(cell or "").strip()
            if idx >= 2 and ("结项" in h or "closed" in h.lower()):
                closed_col = idx
                break
    n = 0
    for row in rows:
        if not row or not row[0]:
            continue
        code = str(row[0]).strip()
        if kind == "project":
            p = db.scalar(select(Project).where(Project.code == code)) or Project(code=code)
            p.name = str((row[1] if len(row) > 1 else None) or code)
            closed_val = row[closed_col] if len(row) > closed_col else None
            p.closed = str(closed_val or "").strip() in ("是", "1", "Y", "y", "True", "true")
            db.add(p)
        else:
            m = db.scalar(select(Material).where(Material.code == code)) or Material(code=code)
            m.name, m.spec, m.unit = str(row[1]), (str(row[2]) if row[2] else None), str(row[3] or "个")
            m.unit_price = row[4] if row[4] not in (None, "") else m.unit_price
            m.category = str(row[5]) if len(row) > 5 and row[5] else None
            db.add(m)
        n += 1
    db.flush()
    return n


def valid_doc_type(db: Session, t: str) -> bool:
    return t in dict_codes(db, "DOC_TYPE")

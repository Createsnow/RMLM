"""金蝶单据镜像（只读，不回写金蝶）与开单绑定 / 错绑撤销。

主路径：领料申请审核通过并接单后，按金蝶非作废出库单备注中的申请号匹配明细，
唯一匹配时自动生成领用行，金蝶审核生效后使用人签收。手工录入 / Excel 导入只作应急兜底。
主数据：物料已接金蝶 WebAPI（master_sync.py）；项目档案的表单待确认。
"""
import asyncio
import re
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple, Protocol

from openpyxl import load_workbook
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....api.serial import s
from ....core import clock
from ....core.errors import BizError
from ....db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, Project, ReqItem, Requisition, User
from ....platform.common import D, add_todo, close_todos, dict_codes, notify, period_of, purge_todos
from ....platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ....platform.policies import is_admin, require_perm
from ....platform.queries import issued_qty, issued_quantities, list_period_closes, period_closed
from ...ledger import api as ledger_api
from ...recon import api as recon_api
from ...requisition import api as reqsvc

DOC_TYPES = {"LL", "AB", "TL"}


class ErpReader(Protocol):
    """金蝶只读接口约定。

    fetch_materials 每行：code, name, spec, unit, category, erp_id, forbidden(bool), modified_at(datetime|None)。
    fetch_docs 每张单据：no, doc_type(LL/AB/TL), doc_date, erp_doc_status, erp_cancel_status,
        erp_bill_type, erp_modified_at, remark, modified_at(datetime|None),
        lines=[{line_no, material_code, qty, unit_price, project_code}]。
        since 为空表示全量；否则只要修改时间 >= since 的单据。只返回研发领料（LL）。
    fetch_in_docs 其他入库单增量拉取，格式同上；统一返回退库单 TL。
    fetch_doc 按单号取一张退库单（TL，其他入库单），格式同上；没有返回 None。
    """

    def fetch_docs(self, since: datetime | None = None) -> list[dict]: ...
    def fetch_in_docs(self, since: datetime | None = None) -> list[dict]: ...
    def fetch_doc(self, bill_no: str, doc_type: str) -> dict | None: ...
    def fetch_projects(self) -> list[dict]: ...
    def fetch_materials(self, since: datetime | None = None) -> list[dict]: ...


async def save_doc(db: AsyncSession, op: User | None, data: dict, source: str = "MANUAL") -> ErpDoc:
    if op is not None:
        require_perm(op, "erp:manage")
    no = (data.get("no") or "").strip()
    if not no:
        raise BizError("单据号必填")
    if await db.scalar(select(ErpDoc.id).where(ErpDoc.no == no)):
        raise BizError(f"单据 {no} 已存在")
    dtype = data.get("doc_type")
    if dtype not in DOC_TYPES:
        raise BizError("单据类型不正确")
    ddate = date.fromisoformat(str(data.get("doc_date") or clock.today()))
    if source != "API_REF" and await period_closed(db, ddate):
        raise BizError(f"{ddate:%Y-%m} 已关账，不能再录入该月单据")
    doc_status = (str(data.get("erp_doc_status") or "").strip().upper()) or ("C" if source != "API" else None)
    cancel_status = (str(data.get("erp_cancel_status") or "").strip().upper()) or ("A" if source != "API" else None)
    bill_type = (str(data.get("erp_bill_type") or data.get("bill_type") or "").strip()) or None
    raw_mod = data.get("erp_modified_at") if data.get("erp_modified_at") is not None else data.get("modified_at")
    if isinstance(raw_mod, str) and raw_mod.strip():
        try:
            erp_mod = datetime.fromisoformat(raw_mod.strip()).replace(microsecond=0)
        except ValueError:
            erp_mod = None
    elif isinstance(raw_mod, datetime):
        erp_mod = raw_mod.replace(microsecond=0)
    else:
        erp_mod = None
    doc = ErpDoc(no=no, doc_type=dtype, doc_date=ddate,
                 erp_doc_status=doc_status, erp_cancel_status=cancel_status,
                 erp_bill_type=bill_type, erp_modified_at=erp_mod,
                 remark=data.get("remark"), source=source,
                 created_by=op.id if op else None)
    lines = data.get("lines") or []
    if not lines:
        raise BizError("单据至少一行")
    seen = set()
    for i, ln in enumerate(lines, start=1):
        line_no = int(ln.get("line_no") or i)
        if line_no in seen:
            raise BizError(f"行号 {line_no} 重复")
        seen.add(line_no)
        m = await db.scalar(select(Material).where(Material.code == str(ln.get("material_code") or "").strip()))
        if not m:
            raise BizError(f"第 {line_no} 行物料编码不存在：{ln.get('material_code')}")
        q = D(ln.get("qty"))
        if q <= 0:
            raise BizError(f"第 {line_no} 行数量不正确")
        price = ln.get("unit_price")
        raw_entry_id = ln.get("erp_entry_id")
        raw_src_entry_id = ln.get("src_entry_id")
        erp_entry_id = int(raw_entry_id) if raw_entry_id not in (None, "") and int(raw_entry_id) > 0 else None
        src_entry_id = int(raw_src_entry_id) if raw_src_entry_id not in (None, "") and int(raw_src_entry_id) > 0 else None
        src_bill_type = str(ln.get("src_bill_type") or "").strip() or None
        src_bill_no = str(ln.get("src_bill_no") or "").strip() or None
        doc.lines.append(ErpLine(
            line_no=line_no, material_id=m.id, qty=q, project_code=ln.get("project_code"),
            unit_price=D(price) if price not in (None, "") else None,
            erp_entry_id=erp_entry_id,
            src_bill_type=src_bill_type,
            src_bill_no=src_bill_no,
            src_entry_id=src_entry_id,
        ))
        if price not in (None, "") and dtype in ("LL", "AB"):
            m.unit_price = price  # 同步 ERP 单价
    db.add(doc)
    await db.flush()
    return doc


async def set_erp_status(
    db: AsyncSession,
    op: User,
    doc: ErpDoc,
    erp_doc_status: str,
    erp_cancel_status: str = "A",
) -> ErpDoc:
    """更新手工/导入单据的金蝶单据状态与作废状态（仅领料专员/管理员；金蝶同步单据只读，通过同步更新）。"""
    require_perm(op, "erp:manage")
    if doc.source in ("API", "API_REF"):
        raise BizError(f"单据 {doc.no} 来自金蝶同步，其状态以金蝶为准，请通过同步更新")
    st = (erp_doc_status or "").strip().upper()
    cancel = (erp_cancel_status or "A").strip().upper()
    if st not in DOC_STATUS_NAMES:
        raise BizError(f"金蝶单据状态不正确：{erp_doc_status}")
    if cancel not in CANCEL_STATUS_NAMES:
        raise BizError(f"金蝶作废状态不正确：{erp_cancel_status}")
    if (doc.erp_doc_status != st or doc.erp_cancel_status != cancel) and await period_closed(db, doc.doc_date):
        raise BizError(f"{doc.doc_date:%Y-%m} 已关账，不能再修改该月单据的金蝶状态")
    doc.erp_doc_status = st
    doc.erp_cancel_status = cancel
    await after_doc_change(db, doc)
    return doc


async def after_doc_change(db: AsyncSession, doc: ErpDoc) -> None:
    if doc.doc_type not in ("LL", "AB") or not doc.erp_approved:
        return
    line_ids = list((await db.scalars(select(ErpLine.id).where(ErpLine.doc_id == doc.id))).all())
    if not line_ids:
        return
    for line in (
        await db.scalars(
            select(LedgerLine).where(
                LedgerLine.erp_line_id.in_(line_ids),
                LedgerLine.level == 1,
                LedgerLine.signed.is_(False),
            )
        )
    ).all():
        await add_todo(db, line.holder_id, "SIGN", f"请签收物料 {line.code}", "line", line.id, dedupe=True)


async def warehouse_receive(db: AsyncSession, op: User, doc: ErpDoc, *, repeated: set[int] | None = None) -> ErpDoc:
    require_perm(op, "wh:receive")
    # 单张和批量共用同一把单头锁，锁定读后才判断是否已经收货。
    await db.refresh(doc, attribute_names=["doc_type", "erp_doc_status", "erp_cancel_status",
                                           "received", "received_by", "received_at"], with_for_update=True)
    if doc.doc_type != "TL":
        raise BizError("只有退库单（其他入库单）需要确认实物")
    if not doc.erp_approved:
        raise BizError(f"单据 {doc.no} 在金蝶尚未审核或已作废，审核生效后再确认实物")
    if doc.received:
        if repeated is not None:
            repeated.add(doc.id)
    else:
        doc.received, doc.received_by, doc.received_at = True, op.id, clock.now()
        await db.flush()
    return doc


async def warehouse_receive_batch(db: AsyncSession, op: User, doc_ids: list[int], *,
                                  repeated: set[int] | None = None) -> list[ErpDoc]:
    """批量确认退库单实物收货（整批原子生效，任一单据不符合条件则全部回滚）。"""
    require_perm(op, "wh:receive")
    unique_ids = list(dict.fromkeys(int(i) for i in doc_ids))
    if not unique_ids:
        raise BizError("请至少选择一张退库单")
    updated: dict[int, ErpDoc] = {}
    async with db.begin_nested():
        for did in sorted(unique_ids):
            doc = await db.get(ErpDoc, did)
            if not doc:
                raise BizError(f"单据 #{did} 不存在", 404)
            updated[did] = await warehouse_receive(db, op, doc, repeated=repeated)
    return [updated[did] for did in unique_ids]


REQ_NO = re.compile(r"REQ-\d{8}-\d{4}")
AUTO_SOURCES = ("API", "IMPORT")


class _Candidate(NamedTuple):
    doc: ErpDoc
    line: ErpLine
    req: Requisition
    item: ReqItem
    issued: Decimal
    qty: Decimal


async def _binding_candidates(db: AsyncSession, *, auto: bool) -> list[_Candidate]:
    """建议和自动配单使用同一批量匹配规则。未接单候选也参与歧义判定。"""
    bound = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
    stmt = (
        select(ErpLine, ErpDoc).join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
        .options(noload(ErpDoc.lines))
        .where(
            ErpDoc.doc_type.in_(("LL", "AB")),
            or_(ErpDoc.erp_cancel_status.is_(None), ErpDoc.erp_cancel_status != "B"),
            ErpDoc.remark.like("%REQ-%"),
            ErpLine.qty > 0,
            ErpLine.id.not_in(bound),
        )
        .order_by(ErpDoc.id if auto else ErpDoc.id.desc(), ErpLine.line_no)
    )
    if auto:
        stmt = stmt.where(ErpDoc.source.in_(AUTO_SOURCES))
    rows = (await db.execute(stmt)).all()
    nos_by_doc: dict[int, list[str]] = {}
    all_req_nos: set[str] = set()
    closed = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}
    for _, doc in rows:
        if doc.id in nos_by_doc or period_of(doc.doc_date) in closed:
            continue
        nos_by_doc[doc.id] = list(dict.fromkeys(REQ_NO.findall(doc.remark or "")))
        all_req_nos.update(nos_by_doc[doc.id])
    if not all_req_nos:
        return []

    reqs_by_no = {
        r.no: r
        for r in (
            await db.scalars(
                select(Requisition).where(Requisition.no.in_(list(all_req_nos)), Requisition.status == "APPROVED")
            )
        ).all()
    }
    if not reqs_by_no:
        return []

    item_ids = [it.id for r in reqs_by_no.values() for it in r.items]
    issued_by_item = await issued_quantities(db, item_ids)
    candidates = []
    for ln, doc in rows:
        for no in nos_by_doc.get(doc.id, ()):
            req = reqs_by_no.get(no)
            if not req:
                continue
            for item in req.items:
                if item.material_id != ln.material_id:
                    continue
                issued = issued_by_item.get(item.id, D(0))
                if issued + D(ln.qty) <= D(item.qty):
                    candidates.append(_Candidate(doc, ln, req, item, issued, D(ln.qty)))
    return candidates


async def suggestions(db: AsyncSession) -> list[dict]:
    """同一出库行可能命中多份申请，保留全部候选供前端核对。"""
    candidates = await _binding_candidates(db, auto=False)
    if not candidates:
        return []
    mat_ids = {c.line.material_id for c in candidates}
    mat_cache = (
        {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(mat_ids)))).all()}
        if mat_ids else {}
    )
    proj_ids = {c.req.project_id for c in candidates}
    proj_cache = (
        {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(proj_ids)))).all()}
        if proj_ids else {}
    )
    uid_set = {uid for c in candidates for uid in (c.req.user_id, c.req.issue_claimed_by) if uid}
    user_cache = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(uid_set)))).all())
        if uid_set else {}
    )

    out = []
    for doc, ln, r, it, issued, qty in candidates:
        m = mat_cache.get(ln.material_id)
        p = proj_cache.get(r.project_id)
        status_name = (
            DOC_STATUS_NAMES.get(doc.erp_doc_status, doc.erp_doc_status)
            if doc.erp_doc_status else None
        )
        cancel_name = (
            CANCEL_STATUS_NAMES.get(doc.erp_cancel_status, doc.erp_cancel_status)
            if doc.erp_cancel_status else None
        )
        out.append({
            "erp_line_id": ln.id,
            "erp_doc_id": doc.id,
            "erp_doc_no": doc.no,
            "erp_doc_type": doc.doc_type,
            "erp_doc_date": s(doc.doc_date),
            "erp_doc_status": doc.erp_doc_status,
            "erp_doc_status_name": status_name,
            "erp_cancel_status": doc.erp_cancel_status,
            "erp_cancel_status_name": cancel_name,
            "erp_approved": doc.erp_approved,
            "erp_remark": doc.remark,
            "erp_project_code": ln.project_code,
            "erp_line_no": ln.line_no,
            "req_id": r.id,
            "req_item_id": it.id,
            "req_no": r.no,
            "req_user": user_cache.get(r.user_id),
            "req_project": p.code if p else None,
            "issue_claimed_by_id": r.issue_claimed_by,
            "issue_claimed_by": user_cache.get(r.issue_claimed_by) if r.issue_claimed_by else None,
            "material_code": m.code if m else None,
            "material": m.name if m else None,
            "spec": m.spec if m else None,
            "unit": m.unit if m else None,
            "req_qty": s(it.qty),
            "issued_qty": s(issued),
            "remaining_qty": s(D(it.qty) - issued),
            "qty": s(qty),
        })
    return out


async def line_bound(db: AsyncSession, erp_line_id: int) -> bool:
    return await db.scalar(select(LedgerLine.id).where(LedgerLine.erp_line_id == erp_line_id).limit(1)) is not None


async def auto_bind(db: AsyncSession) -> int:
    """为同步或导入的非作废出库行匹配已通过的申请。唯一命中的申请已接单才绑定。
    未审核的金蝶单据可先绑定，审核生效后才能签收。返回本次绑定的行数。"""
    # 整轮先试算再写入。多张出库单争用同一项剩余量时，不能按单号顺序抢先绑定。
    candidates = await _binding_candidates(db, auto=True)
    matches = Counter(c.line.id for c in candidates)
    totals: dict[int, Decimal] = {}
    for c in candidates:
        totals[c.item.id] = totals.get(c.item.id, D(0)) + c.qty
    n = 0
    for c in candidates:
        if matches[c.line.id] != 1 or not await reqsvc.issue_claim_valid(db, c.req):
            continue
        if c.issued + totals[c.item.id] > D(c.item.qty):
            continue
        await _bind(db, None, c.item, c.line, expected_qty=c.qty)
        n += 1
    await db.flush()
    return n


async def bind(
    db: AsyncSession, op: User, req_item_id: int, erp_line_id: int, *, expected_qty: Decimal | None = None,
) -> LedgerLine:
    """领料专员手工绑定：须先接单锁定后由当前接单人本人绑定，防止未接单或多人同时开单撞车。"""
    require_perm(op, "issue:bind")
    item = await db.get(ReqItem, req_item_id)
    erp = await db.get(ErpLine, erp_line_id)
    if not item or not erp:
        raise BizError("申请明细或 ERP 单据行不存在")
    return await _bind(db, op, item, erp, expected_qty=expected_qty)


async def bind_batch(
    db: AsyncSession, op: User, pairs: list[tuple[int, int]], *, expected_qtys: dict[int, Decimal] | None = None,
) -> list[LedgerLine]:
    """领料专员批量绑定（支持一次将多张 ERP 领料单的多个单据行绑定到一条或多条申请明细；整批原子生效）。"""
    require_perm(op, "issue:bind")
    if not pairs:
        raise BizError("请至少选择一条要绑定的 ERP 单据行")
    seen_erp: set[int] = set()
    for _, erp_line_id in pairs:
        if erp_line_id in seen_erp:
            raise BizError("同一条 ERP 单据行不能重复绑定")
        seen_erp.add(erp_line_id)
    created: list[LedgerLine] = []
    async with db.begin_nested():
        for req_item_id, erp_line_id in pairs:
            qty = expected_qtys.get(erp_line_id) if expected_qtys else None
            created.append(await bind(db, op, req_item_id, erp_line_id, expected_qty=qty))
    return created


async def _bind(
    db: AsyncSession, op: User | None, item: ReqItem, erp: ErpLine, *, expected_qty: Decimal | None = None,
) -> LedgerLine:
    """把审核通过的申请明细绑定到金蝶领料单行（一物一行），生成领用行。op 为空表示系统自动绑定。"""
    # 锁主单后再锁明细。MySQL 可重复读下，预加载的关联行可能仍是选择时的旧快照。
    doc = await db.get(ErpDoc, erp.doc_id, with_for_update=True, populate_existing=True)
    req = await db.get(Requisition, item.req_id, with_for_update=True, populate_existing=True)
    if not doc or not req:
        raise BizError("申请或 ERP 单据不存在")
    erp = await db.get(ErpLine, erp.id, with_for_update=True, populate_existing=True)
    item = await db.get(ReqItem, item.id, with_for_update=True, populate_existing=True)
    if not erp or erp.doc_id != doc.id or not item or item.req_id != req.id:
        raise BizError("申请明细或 ERP 单据行已变化，请重新选单")
    if doc.doc_type not in ("LL", "AB"):
        raise BizError("只能绑定领料出库单 / A 转 B 单")
    if doc.erp_cancel_status == "B":
        raise BizError(f"金蝶单据 {doc.no} 已作废，不能绑定")
    if await period_closed(db, doc.doc_date):
        raise BizError(f"金蝶单据 {doc.no} 所在月份 {doc.doc_date:%Y-%m} 已关账，不能新增出库绑定")
    if D(erp.qty) <= 0:
        raise BizError("该 ERP 单据行数量为 0 或负数，不能绑定")
    if erp.material_id != item.material_id:
        raise BizError("ERP 单据行的物料编码与申请不一致")
    if expected_qty is not None and D(erp.qty) != expected_qty:
        raise BizError(f"出库单 {doc.no} 第 {erp.line_no} 行数量已变化，请重新选单")
    if await db.scalar(select(LedgerLine.id).where(LedgerLine.erp_line_id == erp.id).limit(1).with_for_update()):
        raise BizError("该 ERP 单据行已绑定（一物一行）")
    if req.status == "CANCELLED":
        raise BizError(f"申请 {req.no} 已撤回，不能再开单")
    if req.status == "RETURNED":
        raise BizError(f"申请 {req.no} 已退单，请待申请人修改重提并重新审核后再开单")
    if req.status != "APPROVED":
        raise BizError("领料申请尚未审核通过，不能开单")
    if not req.issue_claimed_by:
        raise BizError("请先接单后再绑定 ERP 领料单")
    if not await reqsvc.issue_claim_valid(db, req):
        raise BizError("原接单人已不具备办理资格，请由系统管理员核对金蝶开单后接管")
    if op is not None and req.issue_claimed_by != op.id:
        claimer = await db.get(User, req.issue_claimed_by)
        suffix = "，请先接管后再绑定" if is_admin(op) else "，请联系其释放接单后再操作"
        raise BizError(f"该申请已由 {claimer.name if claimer else '其他专员'} 接单处理中{suffix}")
    issued = await issued_qty(db, item, lock=True)
    if issued >= D(item.qty):
        raise BizError(f"申请 {req.no} 的这项物料已开够申请数量 {D(item.qty)}，不能再绑定")
    rest = D(item.qty) - issued
    if D(erp.qty) > rest:
        raise BizError(f"单据行数量 {D(erp.qty)} 超过申请剩余可开数量 {rest}，请核对出库单或补提申请")
    line = await ledger_api.create_line(db, op, req, item, qty=erp.qty, erp_line=erp)
    await recon_api.on_line_bound(db, doc.id, line.id, op)
    await close_todos(db, "erpline", erp.id)
    await reqsvc.close_issue_if_done(db, req)
    src_note = "系统自动绑定" if op is None else "手工绑定"
    await reqsvc.add_log(
        db,
        req,
        "BIND",
        op,
        note=f"{src_note} {doc.no} 第 {erp.line_no} 行 → {line.code}（数量 {D(erp.qty)}）",
        snapshot={"doc_no": doc.no, "line_no": erp.line_no, "line_code": line.code, "qty": str(D(erp.qty)),
                  "claimant_id": req.issue_claimed_by, "line_id": line.id},
    )
    if doc.erp_approved:
        await add_todo(db, line.holder_id, "SIGN", f"请签收物料 {line.code}", "line", line.id)
    return line


async def unbind(db: AsyncSession, op: User, line_id: int, reason: str = "") -> dict:
    """撤销尚未签收的一级领用行绑定（错绑重配用）。已签收或已发生流转记录的领用行不可撤绑，须走冲销流程。"""
    require_perm(op, "issue:unbind")
    line = await db.get(LedgerLine, line_id)
    if not line:
        raise BizError("领用行不存在", 404)
    if line.level != 1:
        raise BizError("只能撤销一级领用行的开单绑定")
    if line.signed:
        raise BizError("该领用行已签收，不能撤销绑定；如登记有误请走冲销流程")
    if line.voided:
        raise BizError("该领用行已作废")
    if await db.scalar(select(Event.id).where(Event.line_id == line.id).limit(1)):
        raise BizError("该领用行已有流转记录，不能撤销绑定")
    if await db.scalar(select(LedgerLine.id).where(LedgerLine.parent_id == line.id).limit(1)):
        raise BizError("该领用行已拆分，不能撤销绑定")
    doc_no = None
    doc_line_no = None
    if line.erp_line_id:
        eln = await db.get(ErpLine, line.erp_line_id)
        if eln:
            doc = await db.get(ErpDoc, eln.doc_id)
            if doc and await period_closed(db, doc.doc_date):
                raise BizError(f"关联 ERP 单据 {doc.no} 所在月份 {doc.doc_date:%Y-%m} 已关账，不能撤销绑定")
            if doc:
                doc_no, doc_line_no = doc.no, eln.line_no

    req = await db.get(Requisition, line.requisition_id)
    line_code = line.code
    holder_id = line.holder_id
    note_txt = (reason or "").strip()

    await close_todos(db, "line", line.id)
    await purge_todos(db, "line", line.id)
    await ledger_api.delete_unsigned_line(db, line)

    if req:
        doc_desc = f"（{doc_no} 第 {doc_line_no} 行）" if doc_no else ""
        log_note = f"撤销未签收领用行 {line_code}{doc_desc}" + (f"：{note_txt}" if note_txt else "")
        await reqsvc.add_log(db, req, "UNBIND", op, note=log_note, snapshot={"line_code": line_code, "doc_no": doc_no})
        if req.status == "APPROVED":
            await reqsvc.push_issue(db, req)
        await notify(
            db,
            holder_id,
            f"{op.name} 撤销了未签收领用行 {line_code} 的开单绑定" + (f"（{note_txt}）" if note_txt else ""),
            "req",
            req.id,
        )
    return {"ok": True, "line_code": line_code, "req_id": req.id if req else None, "doc_no": doc_no}


async def unbind_batch(db: AsyncSession, op: User, line_ids: list[int], reason: str = "") -> list[dict]:
    """批量撤销尚未签收的一级领用行绑定（整批原子生效，任一行不符合条件则全部回滚）。"""
    require_perm(op, "issue:unbind")
    unique_ids = list(dict.fromkeys(int(i) for i in line_ids))
    if not unique_ids:
        raise BizError("请至少选择一条要撤销绑定的领用行")
    results: list[dict] = []
    async with db.begin_nested():
        for lid in unique_ids:
            results.append(await unbind(db, op, lid, reason))
    return results


# ------------------------------------------------------------------ Excel 导入
def _parse_docs_xlsx(fileobj) -> dict[str, dict]:
    wb = load_workbook(fileobj, read_only=True, data_only=True)
    try:
        ws = wb.active
        docs: dict[str, dict] = {}
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            no = str(row[0]).strip()
            approved = str(row[3]).strip() in ("是", "1", "Y", "y", "True", "true")
            d = docs.setdefault(no, {
                "no": no, "doc_type": str(row[1]).strip(),
                "doc_date": (row[2].date().isoformat() if hasattr(row[2], "date") else str(row[2])),
                "erp_doc_status": "C" if approved else "A",
                "erp_cancel_status": "A",
                "remark": row[4], "lines": [],
            })
            src_bill_no = str(row[5]).strip() if len(row) > 5 and row[5] not in (None, "") else None
            d["lines"].append({
                "line_no": row[6], "material_code": row[7], "qty": row[8], "unit_price": row[9],
                "project_code": row[10] if len(row) > 10 else None,
                "src_bill_no": src_bill_no,
            })
        return docs
    finally:
        wb.close()


async def import_docs_xlsx(db: AsyncSession, op: User, fileobj) -> int:
    """应急兜底（金蝶接口未通或故障时）。列：单据号 | 类型(LL/AB/TL) | 日期 | 金蝶已审核(是/否) | 备注 | 源出库单号 | 行号 | 物料编码 | 数量 | 单价 | 项目号"""
    require_perm(op, "erp:manage")
    docs = await asyncio.to_thread(_parse_docs_xlsx, fileobj)
    for d in docs.values():
        await save_doc(db, op, d, source="IMPORT")
    await auto_bind(db)
    return len(docs)


async def valid_doc_type(db: AsyncSession, t: str) -> bool:
    return t in await dict_codes(db, "DOC_TYPE")

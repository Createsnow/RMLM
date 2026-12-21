"""金蝶单据镜像（只读，不回写金蝶）与开单绑定 / 错绑撤销。

主路径：领料申请审核通过并接单后，按金蝶非作废出库单备注中的申请号匹配明细，
唯一匹配时自动生成领用行，金蝶审核生效后使用人签收。手工录入 / Excel 导入只作应急兜底。
主数据：物料已接金蝶 WebAPI（master_sync.py）；项目档案的表单待确认。
"""
import asyncio
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

from openpyxl import load_workbook
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....api.serial import s
from ....core import clock
from ....core.config import settings
from ....core.errors import BizError
from ....db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, Project, ReqItem, Requisition, User
from ....platform.common import D, add_todo, close_todos, dict_codes, notify, period_of, purge_todos
from ....platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ....platform.policies import is_admin, require_perm
from ....platform.queries import issued_qty, list_period_closes, period_closed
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


async def warehouse_receive(db: AsyncSession, op: User, doc: ErpDoc) -> ErpDoc:
    require_perm(op, "wh:receive")
    if doc.doc_type != "TL":
        raise BizError("只有退库单（其他入库单）需要确认实物")
    if not doc.erp_approved:
        raise BizError(f"单据 {doc.no} 在金蝶尚未审核或已作废，审核生效后再确认实物")
    doc.received, doc.received_by, doc.received_at = True, op.id, clock.now()
    return doc


async def warehouse_receive_batch(db: AsyncSession, op: User, doc_ids: list[int]) -> list[ErpDoc]:
    """批量确认退库单实物收货（整批原子生效，任一单据不符合条件则全部回滚）。"""
    require_perm(op, "wh:receive")
    unique_ids = list(dict.fromkeys(int(i) for i in doc_ids))
    if not unique_ids:
        raise BizError("请至少选择一张退库单")
    updated: list[ErpDoc] = []
    async with db.begin_nested():
        for did in unique_ids:
            doc = await db.get(ErpDoc, did)
            if not doc:
                raise BizError(f"单据 #{did} 不存在", 404)
            if doc.doc_type != "TL":
                raise BizError(f"单据 {doc.no} 不是退库单，不能确认实物")
            if not doc.erp_approved:
                raise BizError(f"单据 {doc.no} 在金蝶尚未审核或已作废，审核生效后再确认实物")
            if not doc.received:
                doc.received, doc.received_by, doc.received_at = True, op.id, clock.now()
            updated.append(doc)
    return updated


REQ_NO = re.compile(r"REQ-\d{8}-\d{4}")


def _matching_doc_filters():
    return (
        ErpDoc.doc_type.in_(("LL", "AB")),
        or_(ErpDoc.erp_cancel_status.is_(None), ErpDoc.erp_cancel_status != "B"),
        ErpDoc.remark.like("%REQ-%"),
    )


async def suggestions(db: AsyncSession) -> list[dict]:
    """返回非作废单据的候选明细。保留未接单候选，供前端识别同一出库行命中多份申请的歧义。"""
    docs = list(
        (
            await db.scalars(
                select(ErpDoc)
                .options(noload(ErpDoc.lines))
                .where(*_matching_doc_filters())
                .order_by(ErpDoc.id.desc())
            )
        ).all()
    )
    doc_nos_map: list[tuple[ErpDoc, list[str]]] = []
    all_req_nos: set[str] = set()
    closed = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}
    for doc in docs:
        if period_of(doc.doc_date) in closed:
            continue
        nos = REQ_NO.findall(doc.remark or "")
        if nos:
            doc_nos_map.append((doc, nos))
            all_req_nos.update(nos)
    if not doc_nos_map:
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

    cand_doc_ids = [doc.id for doc, nos in doc_nos_map if any(n in reqs_by_no for n in nos)]
    if not cand_doc_ids:
        return []

    lines_by_doc: dict[int, list[ErpLine]] = {}
    all_doc_lines: list[ErpLine] = []
    for ln in (
        await db.scalars(
            select(ErpLine).where(ErpLine.doc_id.in_(cand_doc_ids), ErpLine.qty > 0).order_by(ErpLine.line_no)
        )
    ).all():
        lines_by_doc.setdefault(ln.doc_id, []).append(ln)
        all_doc_lines.append(ln)
    if not all_doc_lines:
        return []

    bound_erp_ids = set(
        (
            await db.scalars(
                select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.in_([ln.id for ln in all_doc_lines]))
            )
        ).all()
    )
    mat_ids = {ln.material_id for ln in all_doc_lines}
    mat_cache = (
        {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(mat_ids)))).all()}
        if mat_ids else {}
    )
    proj_ids = {r.project_id for r in reqs_by_no.values()}
    proj_cache = (
        {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(proj_ids)))).all()}
        if proj_ids else {}
    )
    uid_set = {uid for r in reqs_by_no.values() for uid in (r.user_id, r.issue_claimed_by) if uid}
    user_cache = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(uid_set)))).all())
        if uid_set else {}
    )

    # 批量计算相关申请明细已开单数量
    req_item_ids = [it.id for r in reqs_by_no.values() for it in r.items]
    issued_by_item: dict[int, Decimal] = {}
    if req_item_ids:
        item_erp_pairs = (
            await db.execute(
                select(LedgerLine.req_item_id, LedgerLine.erp_line_id)
                .where(
                    LedgerLine.req_item_id.in_(req_item_ids),
                    LedgerLine.level == 1,
                    LedgerLine.erp_line_id.is_not(None),
                )
                .distinct()
            )
        ).all()
        used_erp_ids = {int(elid) for _, elid in item_erp_pairs if elid}
        erp_qty_by_id = (
            dict((await db.execute(select(ErpLine.id, ErpLine.qty).where(ErpLine.id.in_(used_erp_ids)))).all())
            if used_erp_ids else {}
        )
        for riid, elid in item_erp_pairs:
            if riid is not None and elid is not None:
                issued_by_item[int(riid)] = issued_by_item.get(int(riid), D(0)) + D(erp_qty_by_id.get(int(elid), 0))

    out = []
    for doc, nos in doc_nos_map:
        reqs = [reqs_by_no[n] for n in dict.fromkeys(nos) if n in reqs_by_no]
        if not reqs:
            continue
        status_name = (
            DOC_STATUS_NAMES.get(doc.erp_doc_status, doc.erp_doc_status)
            if doc.erp_doc_status else None
        )
        cancel_name = (
            CANCEL_STATUS_NAMES.get(doc.erp_cancel_status, doc.erp_cancel_status)
            if doc.erp_cancel_status else None
        )
        for ln in lines_by_doc.get(doc.id, []):
            if ln.id in bound_erp_ids:
                continue
            m = mat_cache.get(ln.material_id)
            for r in reqs:
                p = proj_cache.get(r.project_id)
                for it in r.items:
                    if it.material_id != ln.material_id:
                        continue
                    issued = issued_by_item.get(it.id, D(0))
                    if issued >= D(it.qty) or issued + D(ln.qty) > issue_limit(it):
                        continue  # 已开够或这张单会超出申请数量：不作为建议
                    rem = max(D(0), D(it.qty) - issued)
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
                        "remaining_qty": s(rem),
                        "qty": s(ln.qty),
                    })
    return out


AUTO_SOURCES = ("API", "IMPORT")


def issue_limit(item: ReqItem) -> Decimal:
    """申请明细最多可开单的数量：申请数量 ×（1 + 允许超出比例 RMLM_OVER_ISSUE_PCT），默认不允许超出。"""
    return D(D(item.qty) * (1 + Decimal(settings.over_issue_pct) / 100))


async def line_bound(db: AsyncSession, erp_line_id: int) -> bool:
    return await db.scalar(select(LedgerLine.id).where(LedgerLine.erp_line_id == erp_line_id).limit(1)) is not None


async def auto_bind(db: AsyncSession) -> int:
    """为同步或导入的非作废出库行匹配已通过的申请。唯一命中的申请已接单才绑定。
    未审核的金蝶单据可先绑定，审核生效后才能签收。返回本次绑定的行数。"""
    bound_erp = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
    rows = (
        await db.execute(
            select(ErpLine, ErpDoc).join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
            .where(*_matching_doc_filters(), ErpDoc.source.in_(AUTO_SOURCES),
                   ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
            .order_by(ErpDoc.id, ErpLine.line_no)
        )
    ).all()
    n = 0
    closed = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}
    for ln, doc in rows:
        if period_of(doc.doc_date) in closed:
            continue
        nos = REQ_NO.findall(doc.remark or "")
        if not nos:
            continue
        cands = []
        for r in (await db.scalars(select(Requisition).where(Requisition.no.in_(nos)))).all():
            if r.status != "APPROVED":
                continue
            for it in r.items:
                if it.material_id != ln.material_id:
                    continue
                issued = await issued_qty(db, it)
                if issued >= D(it.qty):
                    continue  # 已开够申请数量；分批到货没开够的，下一张单仍可自动绑定
                if issued + D(ln.qty) > issue_limit(it):
                    continue  # 这张单超出申请剩余数量：不自动绑定，24 小时后派"ERP 有单无明细"由领料专员核对
                cands.append((r, it))
        # 先判唯一再检查接单，避免合单时把尚未接单的同物料候选错误排除。
        if len(cands) != 1:
            continue
        req, item = cands[0]
        if not req.issue_claimed_by:
            continue
        await _bind(db, None, item, ln)
        n += 1
    await db.flush()
    return n


async def bind(db: AsyncSession, op: User, req_item_id: int, erp_line_id: int) -> LedgerLine:
    """领料专员手工绑定：须先接单锁定后由当前接单人本人绑定，防止未接单或多人同时开单撞车。"""
    require_perm(op, "issue:bind")
    item = await db.get(ReqItem, req_item_id)
    erp = await db.get(ErpLine, erp_line_id)
    if not item or not erp:
        raise BizError("申请明细或 ERP 单据行不存在")
    return await _bind(db, op, item, erp)


async def bind_batch(db: AsyncSession, op: User, pairs: list[tuple[int, int]]) -> list[LedgerLine]:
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
            created.append(await bind(db, op, req_item_id, erp_line_id))
    return created


async def _bind(db: AsyncSession, op: User | None, item: ReqItem, erp: ErpLine) -> LedgerLine:
    """把审核通过的申请明细绑定到金蝶领料单行（一物一行），生成领用行。op 为空表示系统自动绑定。"""
    # 最终写入时按最新单据和申请状态复核，防止选单后发生作废、释放或接管。
    doc = await db.get(ErpDoc, erp.doc_id, with_for_update=True, populate_existing=True)
    req = await db.get(Requisition, item.req_id, with_for_update=True, populate_existing=True)
    if not doc or not req:
        raise BizError("申请或 ERP 单据不存在")
    if doc.doc_type not in ("LL", "AB"):
        raise BizError("只能绑定领料出库单 / A 转 B 单")
    if doc.erp_cancel_status == "B":
        raise BizError(f"金蝶单据 {doc.no} 已作废，不能绑定")
    if await period_closed(db, doc.doc_date):
        raise BizError(f"金蝶单据 {doc.no} 所在月份 {doc.doc_date:%Y-%m} 已关账，不能新增出库绑定")
    if D(erp.qty) <= 0:
        raise BizError("该 ERP 单据行数量为 0（可能已在金蝶删除），不能绑定")
    if erp.material_id != item.material_id:
        raise BizError("ERP 单据行的物料与申请不一致")
    if await db.scalar(select(LedgerLine.id).where(LedgerLine.erp_line_id == erp.id)):
        raise BizError("该 ERP 单据行已绑定（一物一行）")
    if req.status == "CANCELLED":
        raise BizError(f"申请 {req.no} 已撤回，不能再开单")
    if req.status == "RETURNED":
        raise BizError(f"申请 {req.no} 已退单，请待申请人修改重提并重新审核后再开单")
    if req.status != "APPROVED":
        raise BizError("申请未经直属上级审核，不能开单")
    if not req.issue_claimed_by:
        raise BizError("请先接单后再绑定 ERP 领料单")
    if op is not None and req.issue_claimed_by != op.id:
        claimer = await db.get(User, req.issue_claimed_by)
        suffix = "，请先接管后再绑定" if is_admin(op) else "，请联系其释放接单后再操作"
        raise BizError(f"该申请已由 {claimer.name if claimer else '其他专员'} 接单处理中{suffix}")
    issued = await issued_qty(db, item)
    if issued >= D(item.qty):
        raise BizError(f"申请 {req.no} 的这项物料已开够申请数量 {D(item.qty)}，不能再绑定")
    rest = issue_limit(item) - issued
    if D(erp.qty) > rest:
        pct = f"（含允许超出 {settings.over_issue_pct}%）" if settings.over_issue_pct else ""
        raise BizError(f"单据行数量 {D(erp.qty)} 超过申请剩余可开数量 {rest}{pct}：请在金蝶核对开单数量，"
                       f"或由申请人补提申请")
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
        snapshot={"doc_no": doc.no, "line_no": erp.line_no, "line_code": line.code, "qty": str(D(erp.qty))},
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

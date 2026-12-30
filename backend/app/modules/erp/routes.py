"""ERP 单据镜像、金蝶同步与开单绑定路由。"""
import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal
import io
import re

from fastapi import APIRouter, Body, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import and_, func, not_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ...api.deps import current_user, get_db, get_or_404
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import DocAlloc, DocRecon, ErpDoc, ErpLine, LedgerLine, Material, User
from ...platform.common import D
from ...platform.k3cloud import K3Error
from ...platform.policies import has_perm, require_perm
from ...platform.queries import (
    doc_source_scopes,
    downstream_docs_by_ll_lines,
    effective_reversed_event_ids,
    list_period_closes,
    live_alloc_by_erp_line,
    managed_recon_doc_ids,
    tl_non_history_doc_ids,
)
from ..ledger import api as ledger_api
from ..recon import api as recon_api
from .serializers import erp_doc_out
from .services import doc_sync, erp as erpsvc

router = APIRouter(prefix="/api")


class ErpLineIn(BaseModel):
    line_no: int | None = None
    material_code: str
    qty: float
    unit_price: float | None = None
    project_code: str | None = None
    erp_entry_id: int | None = None
    src_bill_type: str | None = None
    src_bill_no: str | None = None
    src_entry_id: int | None = None


class ErpDocIn(BaseModel):
    no: str
    doc_type: str
    doc_date: date
    erp_doc_status: str = "C"
    erp_cancel_status: str = "A"
    erp_bill_type: str | None = None
    remark: str | None = None
    lines: list[ErpLineIn]


class ErpStatusIn(BaseModel):
    erp_doc_status: str
    erp_cancel_status: str = "A"


@router.get("/erp/docs/summary")
async def docs_summary(
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if not (has_perm(user, "erp:view") or has_perm(user, "recon:view") or has_perm(user, "disposal:view")):
        require_perm(user, "erp:view")
    rows = (
        await db.execute(
            select(
                ErpDoc.doc_type,
                ErpDoc.erp_doc_status,
                ErpDoc.erp_cancel_status,
                ErpDoc.received,
                ErpDoc.erp_bill_type,
                func.count(),
            ).group_by(
                ErpDoc.doc_type,
                ErpDoc.erp_doc_status,
                ErpDoc.erp_cancel_status,
                ErpDoc.received,
                ErpDoc.erp_bill_type,
            )
        )
    ).all()
    by_type = {t: 0 for t in ("LL", "AB", "TL")}
    total = 0
    pending_receive = 0
    received_docs = 0
    bill_types_set: set[str] = set()
    bill_types_by_type_set: dict[str, set[str]] = {t: set() for t in ("LL", "AB", "TL")}
    for doc_type, doc_status, cancel_status, received, bill_type, cnt in rows:
        n = int(cnt or 0)
        total += n
        if doc_type in by_type:
            by_type[doc_type] += n
        approved = doc_status == "C" and cancel_status != "B"
        if doc_type == "TL":
            if approved and not received:
                pending_receive += n
            if received:
                received_docs += n
        bt = (bill_type or "").strip()
        if bt:
            bill_types_set.add(bt)
            if doc_type in bill_types_by_type_set:
                bill_types_by_type_set[doc_type].add(bt)
    return {
        "issue": by_type["LL"] + by_type["AB"],
        "return": by_type["TL"],
        "total": total,
        "by_type": by_type,
        "bill_types": sorted(bill_types_set),
        "bill_types_by_type": {t: sorted(s_set) for t, s_set in bill_types_by_type_set.items()},
        "pending_receive": pending_receive,
        "received_docs": received_docs,
    }


def _chunks(items: list, size: int = 500):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _id_in_expr(col, ids: list[int]):
    if len(ids) <= 500:
        return col.in_(ids)
    return or_(*(col.in_(batch) for batch in _chunks(ids, 500)))


def _id_not_in_expr(col, ids: list[int]):
    if len(ids) <= 500:
        return col.not_in(ids)
    return and_(*(col.not_in(batch) for batch in _chunks(ids, 500)))


@router.get("/erp/docs")
async def list_docs(
    doc_type: str = "",
    doc_types: str = "",
    doc_id: int | None = None,
    line_id: int | None = None,
    erp_bill_type: str = "",
    q: str = "",
    exact_no: str = "",
    no_contains: str = "",
    erp_doc_status: str = "",
    erp_approved: str = "",
    received: str = "",
    period: str = "",
    date_from: str = "",
    date_to: str = "",
    unbound_only: bool = False,
    exclude_cancelled: bool = False,
    exclude_closed: bool = False,
    material_codes: str = "",
    biz_state: str = "",
    src_scope: str = "",
    exclude_history_src: bool = False,
    compact: bool = False,
    page: int | None = None,
    page_size: int = 500,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if not (has_perm(user, "erp:view") or has_perm(user, "recon:view") or has_perm(user, "disposal:view")):
        require_perm(user, "erp:view")
    stmt = select(ErpDoc).options(noload(ErpDoc.lines))
    if doc_id is not None:
        stmt = stmt.where(ErpDoc.id == doc_id)
    not_cancelled = or_(ErpDoc.erp_cancel_status.is_(None), ErpDoc.erp_cancel_status != "B")
    approved_expr = and_(ErpDoc.erp_doc_status == "C", not_cancelled)
    if exclude_cancelled:
        stmt = stmt.where(not_cancelled)
    closed_periods: set[str] | None = None
    is_tl_query_early = doc_type == "TL" or (biz_state or "").strip().upper() in ("UNALLOC", "RETURN_WORK", "PENDING_RECEIVE")
    if exclude_closed or not (compact and is_tl_query_early):
        closed_periods = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}
    if exclude_closed and closed_periods:
        # 只在配单列表分页前排除已关账月份，金蝶单据查询仍可追溯历史。
        for month in closed_periods:
            y, mo = map(int, month.split("-"))
            stmt = stmt.where(~ErpDoc.doc_date.between(date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])))
    if doc_type:
        stmt = stmt.where(ErpDoc.doc_type == doc_type)
    elif doc_types:
        types = [t.strip().upper() for t in doc_types.split(",") if t.strip()]
        if types:
            stmt = stmt.where(ErpDoc.doc_type.in_(types))
    if erp_bill_type:
        stmt = stmt.where(ErpDoc.erp_bill_type == erp_bill_type.strip())
    if erp_doc_status:
        st_code = erp_doc_status.strip().upper()
        if st_code == "CANCELLED":
            stmt = stmt.where(ErpDoc.erp_cancel_status == "B")
        else:
            stmt = stmt.where(ErpDoc.erp_doc_status == st_code)
    if received in ("1", "true", "True"):
        stmt = stmt.where(ErpDoc.received.is_(True))
    elif received in ("0", "false", "False"):
        stmt = stmt.where(ErpDoc.received.is_(False))
    if erp_approved in ("1", "true", "True", "0", "false", "False"):
        if erp_approved in ("1", "true", "True"):
            stmt = stmt.where(approved_expr)
        elif exclude_cancelled:
            # 作业队列的未审核分组也包含同步时未返回审核状态的单据。
            stmt = stmt.where(approved_expr.is_not(True))
        else:
            stmt = stmt.where(not_(approved_expr))
    if period:
        m_p = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", period.strip())
        if not m_p:
            raise BizError("月份格式应为 YYYY-MM，如 2026-11")
        y, mo = int(m_p.group(1)), int(m_p.group(2))
        stmt = stmt.where(ErpDoc.doc_date >= date(y, mo, 1), ErpDoc.doc_date <= date(y, mo, calendar.monthrange(y, mo)[1]))
    if date_from:
        try:
            stmt = stmt.where(ErpDoc.doc_date >= date.fromisoformat(date_from.strip()))
        except ValueError:
            raise BizError(f"起始日期格式不正确：{date_from}，应为 YYYY-MM-DD") from None
    if date_to:
        try:
            stmt = stmt.where(ErpDoc.doc_date <= date.fromisoformat(date_to.strip()))
        except ValueError:
            raise BizError(f"结束日期格式不正确：{date_to}，应为 YYYY-MM-DD") from None
    bound_erp = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
    biz_filter = (biz_state or "").strip().upper()
    if line_id is not None:
        # 同单另有未绑行时，不能将已绑定的目标分录引向其它分录。
        target = select(ErpLine.doc_id).where(ErpLine.id == line_id)
        if unbound_only or biz_filter == "UNBOUND":
            target = target.where(ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
        stmt = stmt.where(ErpDoc.id.in_(target))
    if unbound_only:
        has_unbound = select(ErpLine.doc_id).where(ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
        stmt = stmt.where(ErpDoc.id.in_(has_unbound))
    mat_code_list = list(dict.fromkeys(c.strip() for c in (material_codes or "").split(",") if c.strip()))
    if mat_code_list:
        by_mat_codes = (
            select(ErpLine.doc_id)
            .join(Material, Material.id == ErpLine.material_id)
            .where(ErpLine.qty > 0, Material.code.in_(mat_code_list))
        )
        if unbound_only or biz_filter == "UNBOUND":
            by_mat_codes = by_mat_codes.where(ErpLine.id.not_in(bound_erp))
        stmt = stmt.where(ErpDoc.id.in_(by_mat_codes))

    reversed_ids: set[int] | None = None

    async def _get_reversed_ids() -> set[int]:
        nonlocal reversed_ids
        if reversed_ids is None:
            reversed_ids = await effective_reversed_event_ids(db)
        return reversed_ids

    def _has_remainder_expr(rev_ids: set[int]):
        live_cond = DocAlloc.event_id.not_in(rev_ids) if rev_ids else true()
        alloc_agg = (
            select(
                DocAlloc.erp_line_id.label("erp_line_id"),
                func.round(func.sum(DocAlloc.qty), 3).label("alloc_qty"),
            )
            .where(live_cond)
            .group_by(DocAlloc.erp_line_id)
            .subquery()
        )
        return (
            select(ErpLine.doc_id)
            .outerjoin(alloc_agg, alloc_agg.c.erp_line_id == ErpLine.id)
            .where(
                ErpLine.doc_id == ErpDoc.id,
                ErpLine.qty > 0,
                ErpLine.qty > func.coalesce(alloc_agg.c.alloc_qty, 0),
            )
            .exists()
        )

    if biz_filter == "UNBOUND":
        has_unbound = select(ErpLine.doc_id).where(ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
        stmt = stmt.where(ErpDoc.doc_type.in_(("LL", "AB")), ErpDoc.id.in_(has_unbound))
    elif biz_filter == "UNALLOC":
        rev_ids = await _get_reversed_ids()
        stmt = stmt.where(ErpDoc.doc_type == "TL", _has_remainder_expr(rev_ids))
    elif biz_filter == "RETURN_WORK":
        # 按行判断余量，与 live_alloc_by_erp_line 一致：仅生效的冲销会释放分摊。
        # 使用单次非相关分组聚合替代多层嵌套相关子查询，保留未审核和历史源单供试算或手动选择。
        rev_ids = await _get_reversed_ids()
        stmt = stmt.where(
            ErpDoc.doc_type == "TL",
            or_(_has_remainder_expr(rev_ids), and_(approved_expr, ErpDoc.received.is_(False))),
        )
    elif biz_filter == "PENDING_RECEIVE":
        stmt = stmt.where(ErpDoc.doc_type == "TL", approved_expr, ErpDoc.received.is_(False))
    elif biz_filter == "RECON_CLOSED":
        closed_ids = select(DocRecon.erp_doc_id).where(DocRecon.state == "CLOSED")
        stmt = stmt.where(ErpDoc.id.in_(managed_recon_doc_ids()), ErpDoc.id.in_(closed_ids))
    elif biz_filter == "HAS_DIFF":
        issue_ids = select(DocRecon.erp_doc_id).where(DocRecon.issue_count > 0, DocRecon.state != "CLOSED")
        stmt = stmt.where(ErpDoc.id.in_(managed_recon_doc_ids()), ErpDoc.id.in_(issue_ids))
    if exact_no.strip():
        stmt = stmt.where(ErpDoc.no == exact_no.strip())
    elif no_contains.strip():
        # 作业页按单号检索，分页前排除备注和来源单中的同名记录。
        stmt = stmt.where(ErpDoc.no.icontains(no_contains.strip(), autoescape=True))
    elif q:
        kw = f"%{q.strip()}%"
        by_line = select(ErpLine.doc_id).where(or_(ErpLine.src_bill_no.like(kw), ErpLine.project_code.like(kw)))
        by_mat = (
            select(ErpLine.doc_id)
            .join(Material, Material.id == ErpLine.material_id)
            .where(or_(Material.code.like(kw), Material.name.like(kw), Material.spec.like(kw)))
        )
        stmt = stmt.where(
            or_(
                ErpDoc.no.like(kw),
                ErpDoc.erp_bill_type.like(kw),
                ErpDoc.remark.like(kw),
                ErpDoc.id.in_(by_line),
                ErpDoc.id.in_(by_mat),
            )
        )

    paginated = page is not None
    page_num = max(1, page or 1)
    size = min(max(page_size, 1), 1000)
    scope_filter = (src_scope or "").strip().upper()
    is_tl_only = doc_type == "TL" or biz_filter in ("UNALLOC", "RETURN_WORK", "PENDING_RECEIVE")
    needs_post_filter = bool(scope_filter or exclude_history_src or biz_filter == "UNALLOC")

    def _empty_resp():
        if paginated:
            return {"items": [], "total": 0, "page": page_num, "page_size": size}
        return []

    # 对纯 TL 查询将 exclude_history_src / src_scope=HISTORY / UNALLOC 下推到分页前的精确 ID 过滤，
    # 避免把数千张默认隐藏的历史源单全部加载并序列化后再在 Python 丢弃。
    if is_tl_only and needs_post_filter:
        if exclude_history_src and scope_filter == "HISTORY":
            return _empty_resp()
        rev_ids = await _get_reversed_ids()
        non_hist_ids = await tl_non_history_doc_ids(db, reversed_ids=rev_ids)
        if scope_filter == "HISTORY":
            if non_hist_ids:
                stmt = stmt.where(_id_not_in_expr(ErpDoc.id, sorted(non_hist_ids)))
            if biz_filter != "UNALLOC":
                needs_post_filter = False
        elif exclude_history_src or biz_filter == "UNALLOC" or scope_filter in ("MANAGED", "MIXED", "NONE"):
            if not non_hist_ids:
                return _empty_resp()
            stmt = stmt.where(_id_in_expr(ErpDoc.id, sorted(non_hist_ids)))
            if not scope_filter and biz_filter != "UNALLOC":
                needs_post_filter = False

    ordered_stmt = stmt.order_by(ErpDoc.id.desc())
    total: int | None = None

    if not needs_post_filter:
        if paginated:
            total = int((await db.scalar(stmt.with_only_columns(func.count(ErpDoc.id)).order_by(None))) or 0)
            if total == 0:
                return _empty_resp()
            docs = list((await db.scalars(ordered_stmt.offset((page_num - 1) * size).limit(size))).all())
        elif mat_code_list:
            docs = list((await db.scalars(ordered_stmt)).all())
        else:
            docs = list((await db.scalars(ordered_stmt.limit(300))).all())
    else:
        docs = list((await db.scalars(ordered_stmt)).all())

    lines_map: dict[int, list[ErpLine]] = defaultdict(list)
    if docs:
        dids = [d.id for d in docs]
        for batch in _chunks(dids):
            for ln in (
                await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_(batch)).order_by(ErpLine.line_no, ErpLine.id))
            ).all():
                lines_map[ln.doc_id].append(ln)

    dispose_lines = [ln for d in docs if d.doc_type == "TL" for ln in lines_map.get(d.id, [])]
    alloc_map = (
        await live_alloc_by_erp_line(db, [ln.id for ln in dispose_lines], reversed_ids=await _get_reversed_ids())
        if dispose_lines else {}
    )
    include_hist_base = (not compact) or (not exclude_history_src)
    scopes = (
        await doc_source_scopes(
            db,
            docs,
            lines_map,
            alloc_map,
            include_ledgers=not compact,
            include_history_baseline=include_hist_base,
            include_requisition_links=True,
            reversed_ids=reversed_ids,
        )
        if docs else {}
    )

    if needs_post_filter:
        filtered: list[ErpDoc] = []
        for d in docs:
            sc = scopes[d.id]
            if exclude_history_src and sc["history_source_only"]:
                continue
            if scope_filter:
                if scope_filter == "MANAGED":
                    if sc["src_scope"] not in ("MANAGED", "MIXED"):
                        continue
                elif sc["src_scope"] != scope_filter:
                    continue
            if biz_filter == "UNALLOC":
                if sc["history_source_only"]:
                    continue
                unalloc_sum = sum(
                    (max(D(0), D(ln.qty) - D(alloc_map.get(ln.id, 0))) for ln in lines_map.get(d.id, [])),
                    D(0),
                )
                if unalloc_sum <= 0:
                    continue
            filtered.append(d)
            if not paginated and len(filtered) >= 300:
                break
        if paginated:
            total = len(filtered)
            start = (page_num - 1) * size
            docs = filtered[start:start + size]
        else:
            docs = filtered

    ll_docs = {d.id: d for d in docs if d.doc_type in ("LL", "AB")}
    ll_lines = [ln for did in ll_docs for ln in lines_map.get(did, [])]
    downstream_map = await downstream_docs_by_ll_lines(db, ll_lines, ll_docs) if ll_lines else {}

    all_lines = [ln for d in docs for ln in lines_map.get(d.id, [])]
    mat_ids = sorted({ln.material_id for ln in all_lines})
    materials_by_id: dict[int, Material] = {}
    if mat_ids:
        for batch in _chunks(mat_ids):
            for m in (await db.scalars(select(Material).where(Material.id.in_(batch)))).all():
                materials_by_id[m.id] = m
    # 领用行仅绑定出库单（LL / AB），对 TL 退库单跳过无效的 LedgerLine.erp_line_id IN 查询。
    ll_line_ids = [ln.id for ln in ll_lines]
    bound_lines: dict[int, list[dict]] = defaultdict(list)
    if ll_line_ids:
        for batch in _chunks(ll_line_ids):
            for elid, lid, code, req_id in (
                await db.execute(
                    select(LedgerLine.erp_line_id, LedgerLine.id, LedgerLine.code, LedgerLine.requisition_id)
                    .where(LedgerLine.erp_line_id.in_(batch), LedgerLine.level == 1)
                    .order_by(LedgerLine.id)
                )
            ).all():
                if elid is not None:
                    bound_lines[int(elid)].append({"id": lid, "code": code, "requisition_id": req_id})
    user_names: dict[int, str] = {}
    if not compact:
        uid_set = {d.received_by for d in docs if d.received_by}
        if uid_set:
            user_names = dict((await db.execute(select(User.id, User.name).where(User.id.in_(uid_set)))).all())
    managed_ids = set(await db.scalars(
        managed_recon_doc_ids().where(ErpLine.doc_id.in_(ll_docs))
    )) if ll_docs else set()
    recon_by_doc = (
        {r.erp_doc_id: r for r in (await db.scalars(select(DocRecon).where(DocRecon.erp_doc_id.in_(managed_ids)))).all()}
        if managed_ids else {}
    )
    items = [
        await erp_doc_out(
            db,
            d,
            user_names=user_names,
            recon_by_doc=recon_by_doc,
            recon_in_scope=d.id in managed_ids,
            doc_lines_override=lines_map.get(d.id, []),
            source_scope=scopes.get(d.id),
            downstream_by_line=downstream_map,
            alloc_by_line=alloc_map,
            materials_by_id=materials_by_id,
            bound_lines=bound_lines,
            closed_periods=closed_periods,
            compact=compact,
        )
        for d in docs
    ]
    if paginated:
        return {
            "items": items,
            "total": total or 0,
            "page": page_num,
            "page_size": size,
        }
    return items


@router.post("/erp/docs")
async def create_doc(body: ErpDocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await erpsvc.save_doc(db, user, body.model_dump())
    await recon_api.run(db)
    return await erp_doc_out(db, doc)


@router.post("/erp/docs/import")
async def import_docs(file: UploadFile = File(...), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    raw = await file.read()
    n = await erpsvc.import_docs_xlsx(db, user, io.BytesIO(raw))
    await recon_api.run(db)
    return {"count": n}


@router.post("/erp/docs/{did}/erp-status")
async def set_erp_status(did: int, body: ErpStatusIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await erpsvc.set_erp_status(db, user, await get_or_404(db, ErpDoc, did, "单据"), body.erp_doc_status, body.erp_cancel_status)
    await recon_api.run(db)
    return await erp_doc_out(db, doc)


class BatchReceiveIn(BaseModel):
    doc_ids: list[int]


@router.post("/erp/docs/receive-batch")
async def receive_batch(body: BatchReceiveIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    repeated: set[int] = set()
    docs = await erpsvc.warehouse_receive_batch(db, user, body.doc_ids, repeated=repeated)
    if len(repeated) < len(docs):
        await recon_api.run(db)
    return {"count": len(docs), "docs": [
        {**await erp_doc_out(db, d), "already_received": d.id in repeated} for d in docs
    ]}


@router.post("/erp/docs/{did}/receive")
async def receive(did: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    repeated: set[int] = set()
    doc = await erpsvc.warehouse_receive(db, user, await get_or_404(db, ErpDoc, did, "单据"), repeated=repeated)
    if not repeated:
        await recon_api.run(db)
    return {**await erp_doc_out(db, doc), "already_received": bool(repeated)}


@router.get("/erp/docs/sync/status")
async def erp_doc_sync_status(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "erp:view")
    return await doc_sync.status(db)


class DocAutoSyncIn(BaseModel):
    enabled: bool
    interval: int


@router.put("/erp/docs/sync/settings")
async def erp_doc_sync_settings(body: DocAutoSyncIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    await doc_sync.save_auto_settings(db, user.id, body.enabled, body.interval)
    return await doc_sync.status(db)


class SyncDocsIn(BaseModel):
    mode: str = ""  # "" | incremental | full | range | bill_nos
    full: bool = False
    date_from: date | None = None
    date_to: date | None = None
    date_field: str = "FDate"  # FDate | FModifyDate
    doc_scope: str = "ALL"  # ALL | OUT | IN
    bill_nos: list[str] = []
    bill_nos_text: str = ""
    all_types: bool = True


@router.post("/erp/docs/sync")
async def erp_doc_sync(
    full: bool = False,
    body: SyncDocsIn | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "erp:manage")
    try:
        if body is None:
            out = await doc_sync.sync_docs(db, full=full)
        else:
            req_mode = (body.mode or "").strip().lower()
            raw_nos = [*body.bill_nos, *([body.bill_nos_text] if body.bill_nos_text else [])]
            if req_mode == "bill_nos" or raw_nos:
                if not any(str(x or "").strip() for x in raw_nos):
                    raise BizError("请输入至少一个金蝶单据号")
                out = await doc_sync.sync_docs(
                    db,
                    bill_nos=raw_nos,
                    doc_scope=body.doc_scope,
                    all_types=body.all_types,
                )
            elif req_mode == "range" or body.date_from is not None or body.date_to is not None:
                out = await doc_sync.sync_docs(
                    db,
                    date_from=body.date_from,
                    date_to=body.date_to,
                    date_field=body.date_field,
                    doc_scope=body.doc_scope,
                    all_types=body.all_types,
                )
            else:
                out = await doc_sync.sync_docs(
                    db,
                    full=full or body.full or req_mode == "full",
                    doc_scope=body.doc_scope,
                    all_types=body.all_types,
                )
    except NotImplementedError as e:
        raise BizError(str(e))
    except K3Error as e:
        raise BizError(str(e), 502)
    await db.commit()
    await recon_api.run(db)
    return out


class FetchDocIn(BaseModel):
    no: str
    doc_type: str = ""


@router.post("/erp/docs/fetch")
async def erp_doc_fetch(body: FetchDocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "erp:manage")
    if not settings.k3_enabled:
        raise BizError("未配置金蝶接口，请在「金蝶单据」手工录入或导入")
    try:
        doc = await doc_sync.fetch_one(db, body.no, body.doc_type)
    except K3Error as e:
        raise BizError(str(e), 502)
    await db.flush()
    await recon_api.run(db)
    return await erp_doc_out(db, doc)


@router.get("/erp/suggestions")
async def suggestions(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "issue:view")
    return await erpsvc.suggestions(db)


class BindIn(BaseModel):
    req_item_id: int
    erp_line_id: int
    expected_qty: Decimal | None = None  # 选单时看到的数量，旧客户端可省略


class BindBatchIn(BaseModel):
    items: list[BindIn]


@router.post("/erp/bind")
async def bind(body: BindIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await erpsvc.bind(db, user, body.req_item_id, body.erp_line_id, expected_qty=body.expected_qty)
    await recon_api.run(db)
    return await ledger_api.line_out(db, line, user)


@router.post("/erp/bind-batch")
async def bind_batch(body: BindBatchIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    pairs = [(x.req_item_id, x.erp_line_id) for x in body.items]
    expected = {x.erp_line_id: x.expected_qty for x in body.items if x.expected_qty is not None}
    lines = await erpsvc.bind_batch(db, user, pairs, expected_qtys=expected)
    await recon_api.run(db)
    return {"count": len(lines), "lines": [await ledger_api.line_out(db, l, user) for l in lines]}


class UnbindIn(BaseModel):
    reason: str = ""


class UnbindBatchIn(BaseModel):
    line_ids: list[int]
    reason: str = ""


@router.post("/erp/unbind/{lid}")
async def unbind(
    lid: int,
    body: UnbindIn | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await erpsvc.unbind(db, user, lid, body.reason if body else "")
    await recon_api.run(db)
    return res


@router.post("/erp/unbind-batch")
async def unbind_batch(body: UnbindBatchIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    items = await erpsvc.unbind_batch(db, user, body.line_ids, body.reason)
    await recon_api.run(db)
    return {"ok": True, "count": len(items), "items": items}

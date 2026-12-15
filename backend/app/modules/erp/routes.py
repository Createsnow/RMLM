"""ERP 单据镜像、金蝶同步与开单绑定路由。"""
import calendar
from collections import defaultdict
from datetime import date
import io
import re

from fastapi import APIRouter, Body, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import ErpDoc, ErpLine, LedgerLine, Material, ReconDiff, User
from ...platform.common import D
from ...platform.k3cloud import K3Error
from ...platform.policies import has_perm, require_perm
from ...platform.queries import (
    doc_source_scopes,
    downstream_docs_by_ll_lines,
    list_period_closes,
    live_alloc_by_erp_line,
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
    ref_line_no: int | None = None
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
    ref_doc_no: str | None = None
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
    docs = list((await db.scalars(select(ErpDoc))).all())
    by_type = {t: 0 for t in ("LL", "AB", "TL", "BF", "TZ")}
    for d in docs:
        if d.doc_type in by_type:
            by_type[d.doc_type] += 1
    issue = by_type["LL"] + by_type["AB"]
    ret = by_type["TL"] + by_type["BF"]
    adjust = by_type["TZ"]
    pending_receive = sum(1 for d in docs if d.doc_type in ("TL", "BF") and d.erp_approved and not d.received)
    received_docs = sum(1 for d in docs if d.doc_type in ("TL", "BF") and d.received)
    pending_tz = sum(1 for d in docs if d.doc_type == "TZ" and not d.finance_approved)
    return {
        "issue": issue,
        "return": ret,
        "adjust": adjust,
        "total": len(docs),
        "by_type": by_type,
        "pending_receive": pending_receive,
        "received_docs": received_docs,
        "pending_tz": pending_tz,
    }


@router.get("/erp/docs")
async def list_docs(
    doc_type: str = "",
    doc_types: str = "",
    q: str = "",
    erp_doc_status: str = "",
    posted: str = "",
    erp_approved: str = "",
    received: str = "",
    finance_approved: str = "",
    exclude_tz: bool = False,
    period: str = "",
    unbound_only: bool = False,
    biz_state: str = "",
    src_scope: str = "",
    exclude_history_src: bool = False,
    page: int | None = None,
    page_size: int = 500,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if not (has_perm(user, "erp:view") or has_perm(user, "recon:view") or has_perm(user, "disposal:view")):
        require_perm(user, "erp:view")
    stmt = select(ErpDoc)
    approved_expr = and_(
        ErpDoc.erp_doc_status == "C",
        or_(ErpDoc.erp_cancel_status.is_(None), ErpDoc.erp_cancel_status != "B"),
    )
    if doc_type:
        stmt = stmt.where(ErpDoc.doc_type == doc_type)
    elif doc_types:
        types = [t.strip().upper() for t in doc_types.split(",") if t.strip()]
        if types:
            stmt = stmt.where(ErpDoc.doc_type.in_(types))
    if exclude_tz:
        stmt = stmt.where(ErpDoc.doc_type != "TZ")
    if erp_doc_status:
        stmt = stmt.where(ErpDoc.erp_doc_status == erp_doc_status.strip().upper())
    if posted in ("1", "true", "True"):
        stmt = stmt.where(ErpDoc.posted.is_(True))
    elif posted in ("0", "false", "False"):
        stmt = stmt.where(ErpDoc.posted.is_(False))
    if received in ("1", "true", "True"):
        stmt = stmt.where(ErpDoc.received.is_(True))
    elif received in ("0", "false", "False"):
        stmt = stmt.where(ErpDoc.received.is_(False))
    if finance_approved in ("1", "true", "True"):
        stmt = stmt.where(ErpDoc.finance_approved.is_(True))
    elif finance_approved in ("0", "false", "False"):
        stmt = stmt.where(ErpDoc.finance_approved.is_(False))
    if erp_approved in ("1", "true", "True", "0", "false", "False"):
        if erp_approved in ("1", "true", "True"):
            stmt = stmt.where(approved_expr)
        else:
            stmt = stmt.where(not_(approved_expr))
    if period:
        m_p = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", period.strip())
        if not m_p:
            raise BizError("月份格式应为 YYYY-MM，如 2026-11")
        y, mo = int(m_p.group(1)), int(m_p.group(2))
        stmt = stmt.where(ErpDoc.doc_date >= date(y, mo, 1), ErpDoc.doc_date <= date(y, mo, calendar.monthrange(y, mo)[1]))
    if unbound_only:
        bound_erp = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
        has_unbound = select(ErpLine.doc_id).where(ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
        stmt = stmt.where(ErpDoc.source != "API_REF", ErpDoc.id.in_(has_unbound))
    biz_filter = (biz_state or "").strip().upper()
    if biz_filter == "UNBOUND":
        bound_erp = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
        has_unbound = select(ErpLine.doc_id).where(ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
        stmt = stmt.where(ErpDoc.doc_type.in_(("LL", "AB")), ErpDoc.source != "API_REF", ErpDoc.id.in_(has_unbound))
    elif biz_filter == "UNALLOC":
        stmt = stmt.where(ErpDoc.doc_type.in_(("TL", "BF")))
    elif biz_filter == "PENDING_RECEIVE":
        stmt = stmt.where(ErpDoc.doc_type.in_(("TL", "BF")), approved_expr, ErpDoc.received.is_(False))
    elif biz_filter == "UNPOSTED":
        stmt = stmt.where(ErpDoc.doc_type != "TZ", approved_expr, ErpDoc.posted.is_(False))
    elif biz_filter == "POSTED":
        stmt = stmt.where(ErpDoc.posted.is_(True))
    elif biz_filter == "HAS_DIFF":
        diff_doc_nos = select(ReconDiff.erp_doc_no).where(
            ReconDiff.erp_doc_no.is_not(None), ReconDiff.diff != 0, ReconDiff.state != "RESOLVED"
        )
        stmt = stmt.where(ErpDoc.no.in_(diff_doc_nos))
    if q:
        kw = f"%{q.strip()}%"
        by_src = select(ErpLine.doc_id).where(ErpLine.src_bill_no.like(kw))
        by_mat = (
            select(ErpLine.doc_id)
            .join(Material, Material.id == ErpLine.material_id)
            .where(or_(Material.code.like(kw), Material.name.like(kw)))
        )
        stmt = stmt.where(
            or_(
                ErpDoc.no.like(kw),
                ErpDoc.remark.like(kw),
                ErpDoc.ref_doc_no.like(kw),
                ErpDoc.id.in_(by_src),
                ErpDoc.id.in_(by_mat),
            )
        )

    paginated = page is not None
    page_num = max(1, page or 1)
    size = min(max(page_size, 1), 1000)
    scope_filter = (src_scope or "").strip().upper()
    needs_post_filter = bool(scope_filter or exclude_history_src or biz_filter == "UNALLOC")
    ordered_stmt = stmt.order_by(ErpDoc.id.desc())
    total: int | None = None

    if not needs_post_filter:
        if paginated:
            total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
            docs = list((await db.scalars(ordered_stmt.offset((page_num - 1) * size).limit(size))).all())
        else:
            docs = list((await db.scalars(ordered_stmt.limit(300))).all())
    else:
        docs = list((await db.scalars(ordered_stmt)).all())

    lines_map: dict[int, list[ErpLine]] = defaultdict(list)
    if docs:
        dids = [d.id for d in docs]
        for ln in (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_(dids)).order_by(ErpLine.line_no, ErpLine.id))).all():
            lines_map[ln.doc_id].append(ln)

    dispose_lines = [ln for d in docs if d.doc_type in ("TL", "BF") for ln in lines_map.get(d.id, [])]
    alloc_map = await live_alloc_by_erp_line(db, [ln.id for ln in dispose_lines]) if dispose_lines else {}
    scopes = await doc_source_scopes(db, docs, lines_map, alloc_map) if docs else {}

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
    materials_by_id = (
        {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(mat_ids)))).all()}
        if mat_ids else {}
    )
    line_ids = [ln.id for ln in all_lines]
    bound_codes_by_line: dict[int, list[str]] = defaultdict(list)
    if line_ids:
        for elid, code in (
            await db.execute(
                select(LedgerLine.erp_line_id, LedgerLine.code)
                .where(LedgerLine.erp_line_id.in_(line_ids), LedgerLine.level == 1)
                .order_by(LedgerLine.id)
            )
        ).all():
            if elid is not None:
                bound_codes_by_line[int(elid)].append(code)
    closed_periods = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}

    uid_set = {uid for d in docs for uid in (d.posted_by, d.received_by, d.finance_by) if uid}
    user_names = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(uid_set)))).all())
        if uid_set else {}
    )
    doc_nos = [d.no for d in docs]
    open_diffs_by_doc = (
        dict(
            (
                await db.execute(
                    select(ReconDiff.erp_doc_no, func.count())
                    .where(ReconDiff.erp_doc_no.in_(doc_nos), ReconDiff.diff != 0, ReconDiff.state != "RESOLVED")
                    .group_by(ReconDiff.erp_doc_no)
                )
            ).all()
        )
        if doc_nos else {}
    )
    items = [
        await erp_doc_out(
            db,
            d,
            user_names=user_names,
            open_diffs_by_doc=open_diffs_by_doc,
            doc_lines_override=lines_map.get(d.id, []),
            source_scope=scopes.get(d.id),
            downstream_by_line=downstream_map,
            alloc_by_line=alloc_map,
            materials_by_id=materials_by_id,
            bound_codes_by_line=bound_codes_by_line,
            closed_periods=closed_periods,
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


class BatchPostedIn(BaseModel):
    doc_ids: list[int]
    posted: bool = True


@router.post("/erp/docs/posted-batch")
async def set_posted_batch(body: BatchPostedIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    docs = await erpsvc.set_posted_batch(db, user, body.doc_ids, body.posted)
    await recon_api.run(db)
    return {"count": len(docs), "docs": [await erp_doc_out(db, d) for d in docs]}


@router.post("/erp/docs/{did}/erp-status")
async def set_erp_status(did: int, body: ErpStatusIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await erpsvc.set_erp_status(db, user, await get_or_404(db, ErpDoc, did, "单据"), body.erp_doc_status, body.erp_cancel_status)
    await recon_api.run(db)
    return await erp_doc_out(db, doc)


@router.post("/erp/docs/{did}/posted")
async def set_posted(did: int, posted: bool, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await erpsvc.set_posted(db, user, await get_or_404(db, ErpDoc, did, "单据"), posted)
    await recon_api.run(db)
    return await erp_doc_out(db, doc)


@router.post("/erp/docs/{did}/finance-approve")
async def finance_approve(did: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await erpsvc.finance_approve(db, user, await get_or_404(db, ErpDoc, did, "单据"))
    await recon_api.run(db)
    return await erp_doc_out(db, doc)


class BatchReceiveIn(BaseModel):
    doc_ids: list[int]


@router.post("/erp/docs/receive-batch")
async def receive_batch(body: BatchReceiveIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    docs = await erpsvc.warehouse_receive_batch(db, user, body.doc_ids)
    return {"count": len(docs), "docs": [await erp_doc_out(db, d) for d in docs]}


@router.post("/erp/docs/{did}/receive")
async def receive(did: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await erp_doc_out(db, await erpsvc.warehouse_receive(db, user, await get_or_404(db, ErpDoc, did, "单据")))


@router.get("/erp/docs/sync/status")
async def erp_doc_sync_status(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await doc_sync.status(db)


class DocAutoSyncIn(BaseModel):
    enabled: bool
    interval: int


@router.put("/erp/docs/sync/settings")
async def erp_doc_sync_settings(body: DocAutoSyncIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    await doc_sync.save_auto_settings(db, user.id, body.enabled, body.interval)
    return await doc_sync.status(db)


@router.post("/erp/docs/sync")
async def erp_doc_sync(full: bool = False, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "erp:manage")
    try:
        out = await doc_sync.sync_docs(db, full=full)
    except NotImplementedError as e:
        raise BizError(str(e))
    except K3Error as e:
        raise BizError(str(e), 502)
    await recon_api.run(db)
    return out


class FetchDocIn(BaseModel):
    no: str
    doc_type: str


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
    return await erp_doc_out(db, doc)


@router.get("/erp/suggestions")
async def suggestions(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "issue:view")
    return await erpsvc.suggestions(db)


class BindIn(BaseModel):
    req_item_id: int
    erp_line_id: int


class BindBatchIn(BaseModel):
    items: list[BindIn]


@router.post("/erp/bind")
async def bind(body: BindIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await erpsvc.bind(db, user, body.req_item_id, body.erp_line_id)
    await recon_api.run(db)
    return await ledger_api.line_out(db, line, user)


@router.post("/erp/bind-batch")
async def bind_batch(body: BindBatchIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    pairs = [(x.req_item_id, x.erp_line_id) for x in body.items]
    lines = await erpsvc.bind_batch(db, user, pairs)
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

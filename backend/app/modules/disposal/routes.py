"""退库核销路由（良品退库与报废退库统一核销金蝶退库单 TL / 其他入库单）。"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...db.models import ErpDoc, ErpLine, LedgerLine, Material, Project, Requisition, User
from ...platform.common import D, period_of
from ...platform.policies import require_perm
from ...platform.queries import doc_source_scopes, effective_reversed_event_ids, live_alloc_by_erp_line
from .services import disposal

router = APIRouter(prefix="/api")


def _is_overdue_diff(created_at, now) -> bool:
    return bool(created_at < now - timedelta(days=7) or period_of(created_at) < period_of(now))


async def _pending_out(db: AsyncSession, items: list[dict]) -> list[dict]:
    if not items:
        return []
    now = clock.now()
    line_ids = {it["event"].line_id for it in items}
    lines_by_id = {
        l.id: l
        for l in (
            await db.scalars(select(LedgerLine).options(noload(LedgerLine.events)).where(LedgerLine.id.in_(line_ids)))
        ).all()
    }
    extra_root_ids = {(l.root_id or l.id) for l in lines_by_id.values()} - set(lines_by_id)
    if extra_root_ids:
        for l in (
            await db.scalars(select(LedgerLine).options(noload(LedgerLine.events)).where(LedgerLine.id.in_(extra_root_ids)))
        ).all():
            lines_by_id[l.id] = l
    mat_ids = {l.material_id for l in lines_by_id.values()}
    mats_by_id = {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(mat_ids)))).all()} if mat_ids else {}
    proj_ids = {l.project_id for l in lines_by_id.values()}
    proj_by_id = {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(proj_ids)))).all()} if proj_ids else {}
    req_ids = {l.requisition_id for l in lines_by_id.values() if l.requisition_id}
    req_by_id = (
        {
            r.id: r
            for r in (
                await db.scalars(
                    select(Requisition).options(noload(Requisition.items)).where(Requisition.id.in_(req_ids))
                )
            ).all()
        }
        if req_ids else {}
    )
    erp_line_ids = {
        lines_by_id[l.root_id or l.id].erp_line_id
        for l in lines_by_id.values()
        if (l.root_id or l.id) in lines_by_id and lines_by_id[l.root_id or l.id].erp_line_id
    }
    erp_lines_by_id = (
        {ln.id: ln for ln in (await db.scalars(select(ErpLine).where(ErpLine.id.in_(erp_line_ids)))).all()}
        if erp_line_ids else {}
    )
    erp_doc_ids = {ln.doc_id for ln in erp_lines_by_id.values()}
    erp_docs_by_id = (
        {
            d.id: d
            for d in (
                await db.scalars(select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.id.in_(erp_doc_ids)))
            ).all()
        }
        if erp_doc_ids else {}
    )
    holder_ids = {it["event"].holder_id for it in items if it["event"].holder_id}
    holder_names = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(holder_ids)))).all())
        if holder_ids else {}
    )
    out = []
    for it in items:
        e = it["event"]
        line = lines_by_id[e.line_id]
        m = mats_by_id[line.material_id]
        proj = proj_by_id.get(line.project_id)
        req = req_by_id.get(line.requisition_id)
        root = lines_by_id.get(line.root_id or line.id)
        src = None
        src_line_no = None
        src_erp_line_id = None
        src_erp_entry_id = None
        if root and root.erp_line_id:
            eln = erp_lines_by_id.get(root.erp_line_id)
            doc = erp_docs_by_id.get(eln.doc_id) if eln else None
            if eln:
                src_line_no = eln.line_no
                src_erp_line_id = eln.id
                src_erp_entry_id = eln.erp_entry_id
            src = doc.no if doc else None
        rest_qty = D(it["rest"])
        alloc_qty = max(D(0), D(e.qty) - rest_qty)
        age_days = max(0, (now.date() - e.created_at.date()).days) if e.created_at else 0
        is_scrap = e.etype == "SCRAP"
        out.append({
            "event_id": e.id,
            "line_id": line.id,
            "requisition_id": line.requisition_id,
            "requisition_no": req.no if req else None,
            "code": line.code,
            "etype": e.etype,
            "return_kind": "SCRAP" if is_scrap else "GOOD",
            "return_kind_name": "报废退库" if is_scrap else "良品退库",
            "material_code": m.code,
            "material": m.name,
            "spec": m.spec,
            "unit": m.unit,
            "project_code": proj.code if proj else None,
            "project_name": proj.name if proj else None,
            "qty": s(e.qty),
            "allocated_qty": s(alloc_qty),
            "rest": s(rest_qty),
            "box": e.box,
            "scrap_reason": e.scrap_reason if is_scrap else None,
            "note": e.note,
            "reason": e.scrap_reason if is_scrap else e.note,
            "holder": holder_names.get(e.holder_id),
            "source_doc": src,
            "source_line_no": src_line_no,
            "source_erp_line_id": src_erp_line_id,
            "source_erp_entry_id": src_erp_entry_id,
            "age_days": age_days,
            "overdue_diff": _is_overdue_diff(e.created_at, now) if e.created_at else False,
            "created_at": s(e.created_at),
        })
    return out


@router.get("/disposal/summary")
async def disposal_summary(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """退库核销工作台全局态势汇总（良品退库与报废退库统一口径）。"""
    require_perm(user, "disposal:view")
    now = clock.now()

    reversed_ids = await effective_reversed_event_ids(db)
    all_pending = await disposal.pending_events(db, reversed_ids=reversed_ids)
    good_pending = [it for it in all_pending if it["event"].etype == "RETURN"]
    scrap_pending = [it for it in all_pending if it["event"].etype == "SCRAP"]
    ret_overdue = sum(1 for it in all_pending if it["event"].created_at and _is_overdue_diff(it["event"].created_at, now))

    tl_docs = list((await db.scalars(select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.doc_type == "TL"))).all())
    lines_map: dict[int, list[ErpLine]] = defaultdict(list)
    all_lines: list[ErpLine] = []
    if tl_docs:
        all_lines = list(
            (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_([d.id for d in tl_docs])))).all()
        )
        for ln in all_lines:
            lines_map[ln.doc_id].append(ln)
    alloc_map = await live_alloc_by_erp_line(db, [ln.id for ln in all_lines], reversed_ids=reversed_ids) if all_lines else {}
    scopes = (
        await doc_source_scopes(
            db,
            tl_docs,
            lines_map,
            alloc_map,
            include_ledgers=False,
            include_history_baseline=False,
            include_requisition_links=True,
            reversed_ids=reversed_ids,
        )
        if tl_docs else {}
    )

    ret_unalloc_docs = 0
    ret_unalloc_approved = 0
    ret_recv_managed = 0
    ret_recv_history = 0

    for d in tl_docs:
        scope = scopes[d.id]
        is_hist = scope["history_source_only"]
        unalloc = sum((max(D(0), D(ln.qty) - D(alloc_map.get(ln.id, 0))) for ln in lines_map.get(d.id, [])), D(0))
        if not is_hist and unalloc > 0:
            ret_unalloc_docs += 1
            if d.erp_approved:
                ret_unalloc_approved += 1
        if d.erp_approved and not d.received:
            if is_hist:
                ret_recv_history += 1
            elif scope["linked_to_requisition"]:
                ret_recv_managed += 1

    return {
        "return_pending_events": len(all_pending),
        "return_good_events": len(good_pending),
        "return_scrap_events": len(scrap_pending),
        "return_overdue_events": ret_overdue,
        "return_unalloc_docs": ret_unalloc_docs,
        "return_unalloc_approved_docs": ret_unalloc_approved,
        "return_pending_receive": ret_recv_managed,
        "return_pending_receive_history": ret_recv_history,
        "pending_receive_managed": ret_recv_managed,
        "pending_receive_history": ret_recv_history,
        "overdue_total": ret_overdue,
    }


@router.get("/returns/pending")
async def pending_returns(
    return_kind: str = "",
    kind: str = "",
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询待核销的退库记录（含良品退库与报废退库，可按 return_kind=GOOD/SCRAP 筛选）。"""
    require_perm(user, "disposal:view")
    rk = (return_kind or kind or "").strip().upper()
    etype = "RETURN" if rk == "GOOD" else ("SCRAP" if rk == "SCRAP" else None)
    return await _pending_out(db, await disposal.pending_events(db, etype))


class AllocIn(BaseModel):
    erp_doc_id: int
    event_ids: list[int]


class ManualAllocItem(BaseModel):
    event_id: int
    erp_line_id: int
    qty: Decimal | str | float | int


class ManualAllocIn(BaseModel):
    allocations: list[ManualAllocItem]


@router.post("/returns/allocate")
async def allocate(body: AllocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "disposal:allocate")
    doc = await get_or_404(db, ErpDoc, body.erp_doc_id, "退库单")
    return await disposal.allocate(db, user, doc, body.event_ids)


@router.post("/returns/allocate-manual")
async def allocate_manual(body: ManualAllocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "disposal:allocate")
    items = [
        {"event_id": it.event_id, "erp_line_id": it.erp_line_id, "qty": it.qty}
        for it in body.allocations
    ]
    return await disposal.allocate_manual(db, user, items)

"""退库核销路由（良品退库与报废退库统一核销金蝶退库单 TL / 其他入库单）。"""
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...db.models import ErpDoc, ErpLine, LedgerLine, Material, Project, User
from ...platform.common import D, period_of
from ...platform.policies import require_perm
from ...platform.queries import doc_source_scopes, live_alloc_by_erp_line
from .services import disposal

router = APIRouter(prefix="/api")


def _is_overdue_diff(created_at, now) -> bool:
    return bool(created_at < now - timedelta(days=7) or period_of(created_at) < period_of(now))


async def _pending_out(db: AsyncSession, items: list[dict]) -> list[dict]:
    now = clock.now()
    out = []
    proj_cache: dict[int, Project | None] = {}
    for it in items:
        e = it["event"]
        line = await db.get(LedgerLine, e.line_id)
        m = await db.get(Material, line.material_id)
        if line.project_id not in proj_cache:
            proj_cache[line.project_id] = await db.get(Project, line.project_id)
        proj = proj_cache[line.project_id]
        root = await db.get(LedgerLine, line.root_id or line.id)
        src = None
        src_line_no = None
        src_erp_line_id = None
        src_erp_entry_id = None
        if root and root.erp_line_id:
            eln = await db.get(ErpLine, root.erp_line_id)
            doc = await db.get(ErpDoc, eln.doc_id) if eln else None
            if eln:
                src_line_no = eln.line_no
                src_erp_line_id = eln.id
                src_erp_entry_id = eln.erp_entry_id
            src = doc.no if doc else None
        holder = await db.get(User, e.holder_id)
        rest_qty = D(it["rest"])
        alloc_qty = max(D(0), D(e.qty) - rest_qty)
        age_days = max(0, (now.date() - e.created_at.date()).days) if e.created_at else 0
        is_scrap = e.etype == "SCRAP"
        out.append({
            "event_id": e.id,
            "line_id": line.id,
            "code": line.code,
            "etype": e.etype,
            "return_kind": "SCRAP" if is_scrap else "GOOD",
            "return_kind_name": "报废退库" if is_scrap else "良品退库",
            "material_code": m.code,
            "material": m.name,
            "spec": m.spec,
            "unit": m.unit,
            "project_code": proj.code if proj else None,
            "qty": s(e.qty),
            "allocated_qty": s(alloc_qty),
            "rest": s(rest_qty),
            "box": e.box,
            "scrap_reason": e.scrap_reason if is_scrap else None,
            "note": e.note,
            "reason": e.scrap_reason if is_scrap else e.note,
            "holder": holder.name if holder else None,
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

    all_pending = await disposal.pending_events(db)
    good_pending = [it for it in all_pending if it["event"].etype == "RETURN"]
    scrap_pending = [it for it in all_pending if it["event"].etype == "SCRAP"]
    ret_overdue = sum(1 for it in all_pending if it["event"].created_at and _is_overdue_diff(it["event"].created_at, now))

    tl_docs = list((await db.scalars(select(ErpDoc).where(ErpDoc.doc_type == "TL"))).all())
    lines_map: dict[int, list[ErpLine]] = defaultdict(list)
    all_lines: list[ErpLine] = []
    if tl_docs:
        all_lines = list(
            (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_([d.id for d in tl_docs])))).all()
        )
        for ln in all_lines:
            lines_map[ln.doc_id].append(ln)
    alloc_map = await live_alloc_by_erp_line(db, [ln.id for ln in all_lines]) if all_lines else {}
    scopes = await doc_source_scopes(db, tl_docs, lines_map, alloc_map) if tl_docs else {}

    ret_unalloc_docs = 0
    ret_unalloc_approved = 0
    ret_recv_managed = 0
    ret_recv_history = 0

    for d in tl_docs:
        is_hist = bool((scopes.get(d.id) or {}).get("history_source_only"))
        unalloc = sum((max(D(0), D(ln.qty) - D(alloc_map.get(ln.id, 0))) for ln in lines_map.get(d.id, [])), D(0))
        if not is_hist and unalloc > 0:
            ret_unalloc_docs += 1
            if d.erp_approved:
                ret_unalloc_approved += 1
        if d.erp_approved and not d.received:
            if is_hist:
                ret_recv_history += 1
            else:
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


@router.post("/returns/allocate")
async def allocate(body: AllocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "disposal:allocate")
    doc = await get_or_404(db, ErpDoc, body.erp_doc_id, "退库单")
    return await disposal.allocate(db, user, doc, body.event_ids, "RET")

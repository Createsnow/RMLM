"""退库多对多分摊与整件报废周批次路由。"""
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...db.models import DocAlloc, ErpDoc, ErpLine, Event, LedgerLine, Material, Project, ScrapBatch, User
from ...platform.common import D, period_of
from ...platform.k3cloud import DOC_STATUS_NAMES
from ...platform.policies import require_perm
from ...platform.queries import doc_source_scopes, live_alloc_by_erp_line
from .services import disposal

router = APIRouter(prefix="/api")


def _is_overdue_diff(created_at, now) -> bool:
    return bool(created_at < now - timedelta(days=7) or period_of(created_at) < period_of(now))


async def _pending_out(
    db: AsyncSession,
    items: list[dict],
    *,
    batch_by_event: dict[int, tuple[int, str]] | None = None,
) -> list[dict]:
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
        row = {
            "event_id": e.id, "line_id": line.id, "code": line.code,
            "material_code": m.code, "material": m.name, "spec": m.spec, "unit": m.unit,
            "project_code": proj.code if proj else None,
            "qty": s(e.qty), "allocated_qty": s(alloc_qty), "rest": s(rest_qty),
            "box": e.box, "reason": e.scrap_reason if e.etype == "SCRAP" else e.note,
            "holder": holder.name if holder else None,
            "source_doc": src, "source_line_no": src_line_no,
            "source_erp_line_id": src_erp_line_id, "source_erp_entry_id": src_erp_entry_id,
            "age_days": age_days,
            "overdue_diff": _is_overdue_diff(e.created_at, now) if e.created_at else False,
            "created_at": s(e.created_at),
        }
        if batch_by_event is not None:
            binfo = batch_by_event.get(e.id)
            row["batch_id"] = binfo[0] if binfo else None
            row["batch_no"] = binfo[1] if binfo else None
        out.append(row)
    return out


@router.get("/disposal/summary")
async def disposal_summary(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """退废核销工作台全局态势汇总（与两页签默认口径严格一致）。"""
    require_perm(user, "disposal:view")
    now = clock.now()

    ret_pending = await disposal.pending_events(db, "RETURN")
    scrap_pending = await disposal.pending_events(db, "SCRAP")

    all_batches = list((await db.scalars(select(ScrapBatch))).all())
    in_batch: set[int] = set()
    open_batches = 0
    for b in all_batches:
        in_batch.update(b.event_ids or [])
        if b.status != "BOUND":
            open_batches += 1

    unbatched_scrap = [it for it in scrap_pending if it["event"].id not in in_batch]
    unbatched_boxes = len({(it["event"].box or "未指定") for it in unbatched_scrap})

    ret_overdue = sum(1 for it in ret_pending if it["event"].created_at and _is_overdue_diff(it["event"].created_at, now))
    scrap_overdue = sum(1 for it in scrap_pending if it["event"].created_at and _is_overdue_diff(it["event"].created_at, now))

    dispose_docs = list((await db.scalars(select(ErpDoc).where(ErpDoc.doc_type.in_(("TL", "BF"))))).all())
    lines_map: dict[int, list[ErpLine]] = defaultdict(list)
    all_lines: list[ErpLine] = []
    if dispose_docs:
        all_lines = list(
            (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_([d.id for d in dispose_docs])))).all()
        )
        for ln in all_lines:
            lines_map[ln.doc_id].append(ln)
    alloc_map = await live_alloc_by_erp_line(db, [ln.id for ln in all_lines]) if all_lines else {}
    scopes = await doc_source_scopes(db, dispose_docs, lines_map, alloc_map) if dispose_docs else {}

    ret_unalloc_docs = 0
    ret_unalloc_approved = 0
    ret_recv_managed = 0
    ret_recv_history = 0
    scrap_unalloc_docs = 0
    scrap_unalloc_approved = 0
    scrap_recv_managed = 0
    scrap_recv_history = 0

    for d in dispose_docs:
        is_hist = bool((scopes.get(d.id) or {}).get("history_source_only"))
        unalloc = sum((max(D(0), D(ln.qty) - D(alloc_map.get(ln.id, 0))) for ln in lines_map.get(d.id, [])), D(0))
        if d.doc_type == "TL":
            if not is_hist and unalloc > 0:
                ret_unalloc_docs += 1
                if d.erp_approved:
                    ret_unalloc_approved += 1
            if d.erp_approved and not d.received:
                if is_hist:
                    ret_recv_history += 1
                else:
                    ret_recv_managed += 1
        elif d.doc_type == "BF":
            if not is_hist and unalloc > 0:
                scrap_unalloc_docs += 1
                if d.erp_approved:
                    scrap_unalloc_approved += 1
            if d.erp_approved and not d.received:
                if is_hist:
                    scrap_recv_history += 1
                else:
                    scrap_recv_managed += 1

    return {
        "return_pending_events": len(ret_pending),
        "return_overdue_events": ret_overdue,
        "return_unalloc_docs": ret_unalloc_docs,
        "return_unalloc_approved_docs": ret_unalloc_approved,
        "return_pending_receive": ret_recv_managed,
        "return_pending_receive_history": ret_recv_history,
        "scrap_unbatched_events": len(unbatched_scrap),
        "scrap_unbatched_boxes": unbatched_boxes,
        "scrap_open_batches": open_batches,
        "scrap_overdue_events": scrap_overdue,
        "scrap_unalloc_docs": scrap_unalloc_docs,
        "scrap_unalloc_approved_docs": scrap_unalloc_approved,
        "scrap_pending_receive": scrap_recv_managed,
        "scrap_pending_receive_history": scrap_recv_history,
        "pending_receive_managed": ret_recv_managed + scrap_recv_managed,
        "pending_receive_history": ret_recv_history + scrap_recv_history,
        "overdue_total": ret_overdue + scrap_overdue,
    }


@router.get("/returns/pending")
async def pending_returns(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "disposal:view")
    return await _pending_out(db, await disposal.pending_events(db, "RETURN"))


class AllocIn(BaseModel):
    erp_doc_id: int
    event_ids: list[int]


@router.post("/returns/allocate")
async def allocate(body: AllocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await get_or_404(db, ErpDoc, body.erp_doc_id, "退料单")
    return await disposal.allocate(db, user, doc, body.event_ids, "RET")


@router.get("/scrap/pending")
async def pending_scrap(
    unbatched_only: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "disposal:view")
    batch_by_event: dict[int, tuple[int, str]] = {}
    for b in (await db.scalars(select(ScrapBatch).order_by(ScrapBatch.id.desc()))).all():
        for eid in (b.event_ids or []):
            batch_by_event.setdefault(int(eid), (b.id, b.no))
    items = await disposal.pending_events(db, "SCRAP")
    if unbatched_only:
        items = [it for it in items if it["event"].id not in batch_by_event]
    return await _pending_out(db, items, batch_by_event=batch_by_event)


@router.get("/scrap/batches")
async def batches(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "disposal:view", "erp:view")
    all_batches = list((await db.scalars(select(ScrapBatch).order_by(ScrapBatch.id.desc()))).all())

    # 预加载全部 BF 报废单及其剩余待核销数量，按源单号为每个未完结批次推荐同源报废单
    bf_docs = list((await db.scalars(select(ErpDoc).where(ErpDoc.doc_type == "BF").order_by(ErpDoc.id.desc()))).all())
    bf_by_id = {d.id: d for d in bf_docs}
    bf_lines_by_doc: dict[int, list[ErpLine]] = defaultdict(list)
    bf_line_to_doc: dict[int, int] = {}
    bf_all_lines: list[ErpLine] = []
    if bf_docs:
        bf_all_lines = list(
            (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_([d.id for d in bf_docs])).order_by(ErpLine.line_no, ErpLine.id))).all()
        )
        for ln in bf_all_lines:
            bf_lines_by_doc[ln.doc_id].append(ln)
            bf_line_to_doc[ln.id] = ln.doc_id
    bf_alloc = await live_alloc_by_erp_line(db, [ln.id for ln in bf_all_lines])

    # 预加载已冲销事件与各批次内事件的实际分摊记录，支持多单核销回溯与逐项余量展示
    reversed_ids = await disposal._reversed_ids(db)
    all_ev_ids = sorted({int(eid) for b in all_batches for eid in (b.event_ids or []) if eid})
    allocs_by_event: dict[int, list[DocAlloc]] = defaultdict(list)
    if all_ev_ids:
        for a in (await db.scalars(select(DocAlloc).where(DocAlloc.event_id.in_(all_ev_ids)))).all():
            allocs_by_event[a.event_id].append(a)

    recv_uids = {d.received_by for d in bf_docs if d.received_by}
    user_names = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(list(recv_uids))))).all())
        if recv_uids else {}
    )

    out = []
    for b in all_batches:
        evs = [await db.get(Event, i) for i in (b.event_ids or [])]
        doc = bf_by_id.get(b.erp_doc_id) if b.erp_doc_id else None
        if b.erp_doc_id and doc is None:
            doc = await db.get(ErpDoc, b.erp_doc_id)
        items = []
        src_doc_nos: set[str] = set()
        src_entry_ids: set[int] = set()
        mat_ids: set[int] = set()
        batch_doc_alloc: dict[int, Decimal] = defaultdict(lambda: D(0))
        total_qty = D(0)
        allocated_qty = D(0)
        rest_qty = D(0)
        active_item_count = 0
        reversed_item_count = 0

        for e in evs:
            if not e:
                continue
            ln = await db.get(LedgerLine, e.line_id)
            mat = await db.get(Material, ln.material_id)
            is_rev = e.id in reversed_ids
            ev_alloc = D(0)
            if not is_rev:
                for a in allocs_by_event.get(e.id, []):
                    ev_alloc += D(a.qty)
                    did = bf_line_to_doc.get(a.erp_line_id)
                    if did is None:
                        eln = await db.get(ErpLine, a.erp_line_id)
                        did = eln.doc_id if eln else None
                    if did:
                        batch_doc_alloc[did] += D(a.qty)
            ev_rest = D(0) if is_rev else max(D(0), D(e.qty) - ev_alloc)
            if is_rev:
                reversed_item_count += 1
            else:
                active_item_count += 1
                total_qty += D(e.qty)
                allocated_qty += ev_alloc
                rest_qty += ev_rest
                if ev_rest > 0:
                    mat_ids.add(mat.id)
            src_no, _, src_eid = await disposal._root_erp_info(db, e.line_id)
            if not is_rev:
                if src_no:
                    src_doc_nos.add(src_no)
                if src_eid:
                    src_entry_ids.add(src_eid)
            items.append({
                "event_id": e.id, "line_id": e.line_id, "code": e.code,
                "qty": s(e.qty), "allocated_qty": s(ev_alloc), "rest": s(ev_rest),
                "reversed": is_rev, "reason": e.scrap_reason,
                "material_code": mat.code, "material": mat.name, "spec": mat.spec, "unit": mat.unit,
                "source_doc": src_no, "source_erp_entry_id": src_eid,
                "created_at": s(e.created_at),
            })

        # 汇总该批次关联的全部金蝶报废单（含多次分批核销）
        doc_ids_ordered = list(batch_doc_alloc.keys())
        if doc and doc.id not in batch_doc_alloc:
            doc_ids_ordered.append(doc.id)
        doc_ids_ordered.sort(reverse=True)
        erp_docs_out = []
        for did in doc_ids_ordered:
            dobj = bf_by_id.get(did) or await db.get(ErpDoc, did)
            if not dobj:
                continue
            rname = user_names.get(dobj.received_by) if dobj.received_by else None
            if dobj.received_by and rname is None:
                ru = await db.get(User, dobj.received_by)
                rname = ru.name if ru else None
            erp_docs_out.append({
                "id": dobj.id,
                "no": dobj.no,
                "doc_date": s(dobj.doc_date),
                "erp_doc_status": dobj.erp_doc_status,
                "erp_doc_status_name": DOC_STATUS_NAMES.get(dobj.erp_doc_status, dobj.erp_doc_status) if dobj.erp_doc_status else None,
                "erp_cancel_status": dobj.erp_cancel_status,
                "erp_approved": dobj.erp_approved,
                "received": dobj.received,
                "received_by": rname,
                "received_at": s(dobj.received_at),
                "allocated_qty": s(batch_doc_alloc.get(did, D(0))),
            })

        suggested_docs = []
        if b.status != "BOUND" and (src_doc_nos or src_entry_ids) and mat_ids:
            for bf in bf_docs:
                matched_lines = 0
                exact_lines = 0
                unalloc_total = D(0)
                for bln in bf_lines_by_doc.get(bf.id, []):
                    rem = max(D(0), D(bln.qty) - D(bf_alloc.get(bln.id, 0)))
                    if rem <= 0:
                        continue
                    unalloc_total += rem
                    if bln.material_id not in mat_ids:
                        continue
                    if bln.src_entry_id and bln.src_entry_id in src_entry_ids:
                        matched_lines += 1
                        exact_lines += 1
                    elif bln.src_bill_no and bln.src_bill_no in src_doc_nos:
                        matched_lines += 1
                if matched_lines > 0 and unalloc_total > 0:
                    suggested_docs.append({
                        "id": bf.id,
                        "no": bf.no,
                        "doc_date": s(bf.doc_date),
                        "erp_approved": bf.erp_approved,
                        "exact_lines": exact_lines,
                        "matched_lines": matched_lines,
                        "unallocated_qty": s(unalloc_total),
                    })
            suggested_docs.sort(key=lambda x: (not x["erp_approved"], -x["exact_lines"], -x["matched_lines"], -x["id"]))

        all_received = bool(erp_docs_out) and all(d["received"] for d in erp_docs_out)
        unreceived_doc_count = sum(1 for d in erp_docs_out if d["erp_approved"] and not d["received"])

        out.append({
            "id": b.id, "no": b.no, "box": b.box, "week": b.week, "status": b.status,
            "erp_doc_id": doc.id if doc else None,
            "erp_doc_no": doc.no if doc else None,
            "received": doc.received if doc else False,
            "erp_docs": erp_docs_out,
            "all_received": all_received,
            "unreceived_doc_count": unreceived_doc_count,
            "total_qty": s(total_qty),
            "allocated_qty": s(allocated_qty),
            "rest_qty": s(rest_qty),
            "active_item_count": active_item_count,
            "reversed_item_count": reversed_item_count,
            "created_at": s(b.created_at),
            "source_docs": sorted(src_doc_nos),
            "suggested_docs": suggested_docs[:5],
            "items": items,
        })
    return out


@router.post("/scrap/batches/build")
async def build_batches(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "scrap:build")
    return {"created": [b.no for b in await disposal.build_batches(db)]}


@router.post("/scrap/batches/{bid}/bind")
async def bind_batch(bid: int, erp_doc_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    b = await get_or_404(db, ScrapBatch, bid, "批次")
    return await disposal.bind_batch(db, user, b, await get_or_404(db, ErpDoc, erp_doc_id, "报废单"))

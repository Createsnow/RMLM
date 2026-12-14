"""退库多对多分摊与整件报废周批次路由。"""
from collections import defaultdict

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, ScrapBatch, User
from ...platform.common import D
from ...platform.policies import require_perm
from ...platform.queries import live_alloc_by_erp_line
from .services import disposal

router = APIRouter(prefix="/api")


async def _pending_out(db: AsyncSession, items: list[dict]) -> list[dict]:
    out = []
    for it in items:
        e = it["event"]
        line = await db.get(LedgerLine, e.line_id)
        m = await db.get(Material, line.material_id)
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
        out.append({
            "event_id": e.id, "line_id": line.id, "code": line.code, "material_code": m.code,
            "material": m.name, "unit": m.unit, "qty": s(e.qty), "rest": s(it["rest"]), "box": e.box,
            "holder": holder.name, "source_doc": src, "source_line_no": src_line_no,
            "source_erp_line_id": src_erp_line_id, "source_erp_entry_id": src_erp_entry_id,
            "created_at": s(e.created_at),
        })
    return out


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
async def pending_scrap(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "disposal:view")
    return await _pending_out(db, await disposal.pending_events(db, "SCRAP"))


@router.get("/scrap/batches")
async def batches(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "disposal:view", "erp:view")
    all_batches = list((await db.scalars(select(ScrapBatch).order_by(ScrapBatch.id.desc()))).all())

    # 预加载全部 BF 报废单及其剩余待核销数量，按源单号为每个未完结批次推荐同源报废单
    bf_docs = list((await db.scalars(select(ErpDoc).where(ErpDoc.doc_type == "BF").order_by(ErpDoc.id.desc()))).all())
    bf_lines_by_doc: dict[int, list[ErpLine]] = defaultdict(list)
    bf_all_lines: list[ErpLine] = []
    if bf_docs:
        bf_all_lines = list(
            (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_([d.id for d in bf_docs])).order_by(ErpLine.line_no, ErpLine.id))).all()
        )
        for ln in bf_all_lines:
            bf_lines_by_doc[ln.doc_id].append(ln)
    bf_alloc = await live_alloc_by_erp_line(db, [ln.id for ln in bf_all_lines])

    out = []
    for b in all_batches:
        evs = [await db.get(Event, i) for i in b.event_ids]
        doc = await db.get(ErpDoc, b.erp_doc_id) if b.erp_doc_id else None
        items = []
        src_doc_nos: set[str] = set()
        src_entry_ids: set[int] = set()
        mat_ids: set[int] = set()
        for e in evs:
            if not e:
                continue
            ln = await db.get(LedgerLine, e.line_id)
            mat = await db.get(Material, ln.material_id)
            mat_ids.add(mat.id)
            src_no, _, src_eid = await disposal._root_erp_info(db, e.line_id)
            if src_no:
                src_doc_nos.add(src_no)
            if src_eid:
                src_entry_ids.add(src_eid)
            items.append({
                "event_id": e.id, "code": e.code, "qty": s(e.qty), "reason": e.scrap_reason,
                "material_code": mat.code, "material": mat.name,
                "source_doc": src_no, "source_erp_entry_id": src_eid,
            })

        suggested_docs = []
        if b.status != "BOUND" and (src_doc_nos or src_entry_ids):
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

        out.append({
            "id": b.id, "no": b.no, "box": b.box, "week": b.week, "status": b.status,
            "erp_doc_no": doc.no if doc else None, "received": doc.received if doc else False,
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

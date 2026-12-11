"""退库多对多分摊与整件报废周批次路由。"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, ScrapBatch, User
from ...platform.policies import require_perm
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
        if root and root.erp_line_id:
            eln = await db.get(ErpLine, root.erp_line_id)
            doc = await db.get(ErpDoc, eln.doc_id) if eln else None
            src = doc.no if doc else None
        holder = await db.get(User, e.holder_id)
        out.append({
            "event_id": e.id, "line_id": line.id, "code": line.code, "material_code": m.code,
            "material": m.name, "unit": m.unit, "qty": s(e.qty), "rest": s(it["rest"]), "box": e.box,
            "holder": holder.name, "source_doc": src, "created_at": s(e.created_at),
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
    out = []
    for b in (await db.scalars(select(ScrapBatch).order_by(ScrapBatch.id.desc()))).all():
        evs = [await db.get(Event, i) for i in b.event_ids]
        doc = await db.get(ErpDoc, b.erp_doc_id) if b.erp_doc_id else None
        items = []
        for e in evs:
            ln = await db.get(LedgerLine, e.line_id)
            mat = await db.get(Material, ln.material_id)
            items.append({
                "event_id": e.id, "code": e.code, "qty": s(e.qty), "reason": e.scrap_reason,
                "material": mat.name,
            })
        out.append({
            "id": b.id, "no": b.no, "box": b.box, "week": b.week, "status": b.status,
            "erp_doc_no": doc.no if doc else None, "received": doc.received if doc else False,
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

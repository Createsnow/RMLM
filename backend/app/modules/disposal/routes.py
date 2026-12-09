"""退库多对多分摊与整件报废周批次路由。"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, ScrapBatch, User
from ...platform.policies import require_perm
from .services import disposal

router = APIRouter(prefix="/api")


def _pending_out(db: Session, items: list[dict]) -> list[dict]:
    out = []
    for it in items:
        e = it["event"]
        line = db.get(LedgerLine, e.line_id)
        m = db.get(Material, line.material_id)
        root = db.get(LedgerLine, line.root_id or line.id)
        src = db.get(ErpLine, root.erp_line_id).doc.no if root and root.erp_line_id else None
        out.append({
            "event_id": e.id, "line_id": line.id, "code": line.code, "material_code": m.code,
            "material": m.name, "unit": m.unit, "qty": s(e.qty), "rest": s(it["rest"]), "box": e.box,
            "holder": db.get(User, e.holder_id).name, "source_doc": src, "created_at": s(e.created_at),
        })
    return out


@router.get("/returns/pending")
def pending_returns(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "disposal:view")
    return _pending_out(db, disposal.pending_events(db, "RETURN"))


class AllocIn(BaseModel):
    erp_doc_id: int
    event_ids: list[int]


@router.post("/returns/allocate")
def allocate(body: AllocIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = get_or_404(db, ErpDoc, body.erp_doc_id, "退料单")
    return disposal.allocate(db, user, doc, body.event_ids, "RET")


@router.get("/scrap/pending")
def pending_scrap(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "disposal:view")
    return _pending_out(db, disposal.pending_events(db, "SCRAP"))


@router.get("/scrap/batches")
def batches(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "disposal:view", "erp:view")
    out = []
    for b in db.scalars(select(ScrapBatch).order_by(ScrapBatch.id.desc())):
        evs = [db.get(Event, i) for i in b.event_ids]
        doc = db.get(ErpDoc, b.erp_doc_id) if b.erp_doc_id else None
        out.append({
            "id": b.id, "no": b.no, "box": b.box, "week": b.week, "status": b.status,
            "erp_doc_no": doc.no if doc else None, "received": doc.received if doc else False,
            "items": [
                {
                    "event_id": e.id, "code": e.code, "qty": s(e.qty), "reason": e.scrap_reason,
                    "material": db.get(Material, db.get(LedgerLine, e.line_id).material_id).name,
                }
                for e in evs
            ],
        })
    return out


@router.post("/scrap/batches/build")
def build_batches(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "scrap:build")
    return {"created": [b.no for b in disposal.build_batches(db)]}


@router.post("/scrap/batches/{bid}/bind")
def bind_batch(bid: int, erp_doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = get_or_404(db, ScrapBatch, bid, "批次")
    return disposal.bind_batch(db, user, b, get_or_404(db, ErpDoc, erp_doc_id, "报废单"))

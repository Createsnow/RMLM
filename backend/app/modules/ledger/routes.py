"""领用台账、流转动作、扫码识别、延期/续期与冲销路由。"""
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import check_photos, s
from ...core.errors import BizError, forbid
from ...db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, MaterialCode, User
from ...platform import wms
from ...platform.hooks import emit_line_changed, emit_reversal_decided
from ...platform.policies import active_delegates, admin_bypasses_sod, can_view_line, has_perm, is_admin, require_perm
from ...schemas import DecideIn
from .serializers import line_out
from .services import ledger, lineops, scan as scansvc

router = APIRouter(prefix="/api")


def _line(db: Session, user: User, lid: int) -> LedgerLine:
    line = get_or_404(db, LedgerLine, lid, "领用行")
    if not can_view_line(db, user, line):
        raise forbid("无权查看该物料")
    return line


def _pending_sign_by_barcode(db: Session, user: User, code: str) -> LedgerLine | None:
    if not wms.enabled():
        return None
    bc = wms.lookup(code)
    if bc is None:
        return None
    mat = db.scalar(select(Material).where(Material.code == bc.material_code))
    if mat is None:
        return None
    q = select(LedgerLine).where(
        LedgerLine.signed.is_(False), LedgerLine.voided.is_(False), LedgerLine.material_id == mat.id
    )
    if is_admin(user):
        q = q.order_by(LedgerLine.holder_id != user.id, LedgerLine.id)
    else:
        q = q.where(LedgerLine.holder_id == user.id).order_by(LedgerLine.id)
    cands = list(db.scalars(q))
    if bc.out_doc_no:
        docs = {
            l.id: db.scalar(
                select(ErpDoc.no).join(ErpLine, ErpLine.doc_id == ErpDoc.id).where(ErpLine.id == l.erp_line_id)
            )
            for l in cands
            if l.erp_line_id
        }
        cands = [l for l in cands if docs.get(l.id) == bc.out_doc_no]
    if not cands:
        raise BizError(f"条码 {code}（物料 {bc.material_code}）不在你名下的待签收物料里")
    return cands[0]


def _done(db: Session, user: User, line: LedgerLine, extra: dict | None = None) -> dict:
    db.flush()
    db.refresh(line)
    emit_line_changed(db, line)
    d = line_out(db, line, user, full=True)
    if extra:
        d["result"] = extra
    return d


@router.get("/lines")
def list_lines(
    scope: str = "visible",
    status: str = "",
    q: str = "",
    project_id: int | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    lines = ledger.scoped_lines(db, user)
    if scope == "mine":
        lines = [l for l in lines if l.holder_id == user.id]
    if project_id:
        lines = [l for l in lines if l.project_id == project_id]
    if q:
        mats = {m.id: m for m in db.scalars(select(Material))}
        lines = [l for l in lines if q in l.code or q in mats[l.material_id].name or q in mats[l.material_id].code]
    calcs = ledger.load(db, lines)
    out = [line_out(db, l, user, calcs[l.id]) for l in lines]
    if status == "active":
        out = [o for o in out if o["status"] not in ("S6", "S7", "VOID")]
    elif status:
        out = [o for o in out if o["status"] == status]
    return out


@router.get("/lines/by-code/{code}")
def line_by_code(code: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    code = code.strip()
    line = db.scalar(select(LedgerLine).where(LedgerLine.code == code))
    mc = db.scalar(select(MaterialCode).where(MaterialCode.code == code))
    if mc is not None and mc.replaced:
        raise BizError(f"物料码 {code} 已拆分替换（B4），不能再扫；请扫新码")
    if line is None:
        pending = _pending_sign_by_barcode(db, user, code)
        if pending is not None:
            d = line_out(db, pending, user, full=True)
            d["sign_code"] = code
            return d
        raise BizError(f"未找到物料码 {code}")
    if not can_view_line(db, user, line):
        raise forbid("无权查看该物料")
    return line_out(db, line, user, full=True)


@router.get("/lines/{lid}")
def get_line(lid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return line_out(db, _line(db, user, lid), user, full=True)


class PhotoIn(BaseModel):
    photos: list[int] = []
    note: str | None = None


class ConsumeIn(PhotoIn):
    qty: float
    dest: str | None = None
    is_loss: bool = False
    loss_reason: str | None = None
    ship_no: str | None = None
    location_id: int | None = None


class SignIn(PhotoIn):
    codes: list[str] = []


class SplitIn(PhotoIn):
    pieces: list[float]
    loss_qty: float = 0
    loss_reason: str | None = None


class LocIn(PhotoIn):
    location_id: int | None = None
    dest: str = "D04"
    location_text: str | None = None


class BatchSignIn(PhotoIn):
    line_ids: list[int]
    codes: list[str] = []


class TransferIn(BaseModel):
    to_user_id: int | None = None
    reason: str
    external_name: str | None = None


class QtyIn(PhotoIn):
    qty: float


class ScrapIn(PhotoIn):
    mode: str
    qty: float | None = None
    reason: str | None = None
    box: str | None = None


class RenewIn(BaseModel):
    months: int
    reason: str


class DueIn(BaseModel):
    new_date: date
    reason: str


class ConclusionIn(PhotoIn):
    text: str


class ReversalIn(BaseModel):
    event_id: int
    reason: str


class UnlockIn(BaseModel):
    reason: str


@router.post("/lines/{lid}/sign")
def sign(lid: int, body: SignIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lines = lineops.sign(db, line, user, check_photos(db, body.photos, user), body.codes, note=body.note)
    return _done(
        db,
        user,
        line,
        {"lines": [{"id": l.id, "code": l.code, "qty": s(l.qty)} for l in lines]} if len(lines) > 1 else None,
    )


@router.post("/lines/batch-sign")
def batch_sign(body: BatchSignIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    for lid in body.line_ids:
        _line(db, user, lid)
    lines = lineops.batch_sign(db, body.line_ids, user, check_photos(db, body.photos, user), body.codes, note=body.note)
    db.flush()
    return {"signed": len(lines), "lines": [{"id": l.id, "code": l.code, "qty": s(l.qty)} for l in lines]}


@router.get("/wms/barcodes/{code}")
def wms_barcode(code: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not wms.enabled():
        raise BizError("未配置仓储接口")
    code = code.strip()
    bc = wms.lookup(code)
    if bc is None:
        raise BizError(f"仓储系统查不到条码 {code}")
    d = bc.as_dict()
    d["used"] = db.scalar(select(MaterialCode.id).where(MaterialCode.code == code)) is not None
    return d


@router.post("/lines/{lid}/consume")
def consume(lid: int, body: ConsumeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.consume(
        db, line, user, body.qty, body.dest, body.is_loss, body.loss_reason, body.note,
        check_photos(db, body.photos, user), ship_no=body.ship_no, location_id=body.location_id,
    )
    return _done(db, user, line)


@router.post("/lines/{lid}/split")
def split(lid: int, body: SplitIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    res = lineops.split(
        db, line, user, body.pieces, body.loss_qty, body.loss_reason, body.note, check_photos(db, body.photos, user)
    )
    return _done(db, user, line, res)


@router.post("/lines/{lid}/hold")
def hold(lid: int, body: LocIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.hold(
        db, line, user, body.location_id, body.note, check_photos(db, body.photos, user),
        dest=body.dest, location_text=body.location_text,
    )
    return _done(db, user, line)


@router.post("/lines/{lid}/move")
def move(lid: int, body: LocIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.move(
        db, line, user, body.location_id, body.note, check_photos(db, body.photos, user),
        location_text=body.location_text,
    )
    return _done(db, user, line)


@router.post("/lines/{lid}/transfer")
def transfer(lid: int, body: TransferIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.transfer_request(db, line, user, body.to_user_id, body.reason, body.external_name)
    return _done(db, user, line)


@router.post("/transfers/{eid}/assign")
def transfer_assign(eid: int, to_user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ev = get_or_404(db, Event, eid, "转交")
    lineops.transfer_assign(db, ev, user, to_user_id)
    return _done(db, user, db.get(LedgerLine, ev.line_id))


@router.post("/transfers/{eid}/cancel")
def transfer_cancel(eid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ev = get_or_404(db, Event, eid, "转交")
    lineops.transfer_cancel(db, ev, user)
    return _done(db, user, db.get(LedgerLine, ev.line_id))


@router.get("/transfers/external")
def external_transfers(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "transfer:assign")
    out = []
    for e in db.scalars(
        select(Event).where(Event.etype == "TRANSFER_REQ", Event.status == "PENDING", Event.to_user_id.is_(None)).order_by(Event.id)
    ):
        line = db.get(LedgerLine, e.line_id)
        d = line_out(db, line, user)
        out.append({"event_id": e.id, "external": (e.extra or {}).get("external"), "reason": e.reason,
                    "created_at": s(e.created_at), "line": d})
    return out


@router.post("/events/{eid}/conclusion")
def conclusion(eid: int, body: ConclusionIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ev = get_or_404(db, Event, eid, "事件")
    line = _line(db, user, ev.line_id)
    lineops.conclusion(db, ev, user, body.text, check_photos(db, body.photos, user) if body.photos else None)
    return _done(db, user, line)


@router.get("/scan/{code:path}")
def scan(code: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return scansvc.resolve(db, user, code, format_line=line_out)


@router.post("/transfers/{eid}/decide")
def transfer_decide(eid: int, accept: bool, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ev = get_or_404(db, Event, eid, "转交")
    lineops.transfer_decide(db, ev, user, accept)
    line = db.get(LedgerLine, ev.line_id)
    return _done(db, user, line)


@router.post("/lines/{lid}/return")
def return_(lid: int, body: QtyIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.return_(db, line, user, body.qty, body.note, check_photos(db, body.photos, user))
    return _done(db, user, line)


@router.post("/lines/{lid}/scrap")
def scrap(lid: int, body: ScrapIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.scrap(db, line, user, body.mode, body.qty, body.reason, body.box, body.note, check_photos(db, body.photos, user))
    return _done(db, user, line)


@router.post("/lines/{lid}/qconfirm")
def qconfirm(lid: int, body: PhotoIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.quarter_confirm(db, line, user, body.note, check_photos(db, body.photos, user))
    return _done(db, user, line)


@router.post("/lines/{lid}/renew")
def renew(lid: int, body: RenewIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.renew_request(db, line, user, body.months, body.reason)
    return _done(db, user, line)


@router.post("/lines/{lid}/due-change")
def due_change(lid: int, body: DueIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.due_change_request(db, line, user, body.new_date, body.reason)
    return _done(db, user, line)


@router.post("/lines/{lid}/unlock")
def unlock(lid: int, body: UnlockIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = _line(db, user, lid)
    lineops.unlock_line(db, line, user, body.reason)
    return _done(db, user, line)


@router.get("/line-requests")
def line_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    out = []
    for e in db.scalars(select(Event).where(Event.etype.in_(("RENEW", "DUE_CHANGE")), Event.status == "PENDING")):
        line = db.get(LedgerLine, e.line_id)
        if not admin_bypasses_sod(user):
            if user.id in (e.operator_id, line.holder_id):
                continue
            if not has_perm(user, "req:approve"):
                approver = lineops._line_approver(db, line)
                if user.id not in (approver.id, *active_delegates(db, approver.id)):
                    continue
        out.append({
            "id": e.id, "etype": e.etype, "line_id": line.id, "code": line.code, "reason": e.reason,
            "extra": e.extra, "operator": db.get(User, e.operator_id).name, "created_at": s(e.created_at),
            "due_date": s(line.due_date),
        })
    return out


@router.post("/line-requests/{eid}/decide")
def line_request_decide(eid: int, body: DecideIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ev = lineops.line_request_decide(db, get_or_404(db, Event, eid, "申请"), user, body.approve, body.note)
    db.flush()
    emit_line_changed(db, db.get(LedgerLine, ev.line_id))
    return {"ok": True, "status": ev.status}


@router.post("/reversals")
def reversal_request(body: ReversalIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ev = lineops.reversal_request(db, get_or_404(db, Event, body.event_id, "事件"), user, body.reason)
    return {"id": ev.id, "status": ev.status}


@router.get("/reversals")
def reversals(status: str = "PENDING", user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "reversal:view")
    rows = db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == status).order_by(Event.id.desc()))
    out = []
    for e in rows:
        t = db.get(Event, e.reverses_id)
        out.append({
            "id": e.id, "line_id": e.line_id, "code": db.get(LedgerLine, e.line_id).code, "reason": e.reason,
            "target": {"id": t.id, "etype": lineops.etype_name(t.etype), "qty": s(t.qty), "at": s(t.created_at)},
            "operator": db.get(User, e.operator_id).name, "status": e.status, "created_at": s(e.created_at),
        })
    return out


@router.post("/reversals/{eid}/decide")
def reversal_decide(eid: int, body: DecideIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ev = lineops.reversal_decide(db, get_or_404(db, Event, eid, "冲销"), user, body.approve, body.note)
    emit_reversal_decided(db)
    db.flush()
    emit_line_changed(db, db.get(LedgerLine, ev.line_id))
    return {"ok": True, "status": ev.status}

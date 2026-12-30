"""领用台账、流转动作、扫码识别、延期/续期与冲销路由。"""
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import check_photos, s
from ...core.errors import BizError, forbid
from ...db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, MaterialCode, Project, User
from ...platform import wms
from ...platform.hooks import emit_line_changed, emit_reversal_decided
from ...platform.policies import can_view_line, has_perm, is_admin, require_perm
from ...platform.policies.approval import ApprovalRoster
from ...schemas import DecideIn
from .serializers import line_out, lines_out
from .services import assignments, batch_destination, ledger, lineops, scan as scansvc

router = APIRouter(prefix="/api")


async def _line(db: AsyncSession, user: User, lid: int) -> LedgerLine:
    line = await get_or_404(db, LedgerLine, lid, "领用行")
    if not await can_view_line(db, user, line):
        raise forbid("无权查看该物料")
    return line


async def _pending_sign_by_barcode(db: AsyncSession, user: User, code: str) -> LedgerLine | None:
    if not wms.enabled():
        return None
    bc = await wms.lookup(code)
    if bc is None:
        return None
    mat = await db.scalar(select(Material).where(Material.code == bc.material_code))
    if mat is None:
        return None
    q = (
        select(LedgerLine, ErpLine)
        .join(ErpLine, ErpLine.id == LedgerLine.erp_line_id)
        .where(LedgerLine.signed.is_(False), LedgerLine.voided.is_(False), LedgerLine.material_id == mat.id)
    )
    if bc.out_doc_no:
        q = q.join(ErpLine.doc).where(ErpDoc.no == bc.out_doc_no)
    if is_admin(user):
        q = q.order_by(LedgerLine.holder_id != user.id, LedgerLine.id)
    else:
        q = q.where(LedgerLine.holder_id == user.id).order_by(LedgerLine.id)
    first_mismatch = None
    for line, erp in await db.execute(q):
        mismatch = lineops.sign_mismatch(line, erp)
        if not mismatch:
            return line
        first_mismatch = first_mismatch or mismatch
    if first_mismatch:
        raise BizError(first_mismatch)
    raise BizError(f"条码 {code}（物料 {bc.material_code}）不在你名下的待签收物料里")


async def _done(db: AsyncSession, user: User, line: LedgerLine, extra: dict | None = None) -> dict:
    await db.flush()
    await db.refresh(line)
    await emit_line_changed(db, line)
    d = await line_out(db, line, user, full=True)
    if extra:
        d["result"] = extra
    return d


@router.get("/lines")
async def list_lines(
    scope: str = "visible",
    status: str = "",
    q: str = "",
    project_id: int | None = None,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    lines = await ledger.scoped_lines(db, user)
    if scope == "mine":
        lines = [l for l in lines if l.holder_id == user.id]
    if project_id:
        lines = [l for l in lines if l.project_id == project_id]
    calcs = await ledger.load(db, lines)
    out = await lines_out(db, lines, user, calcs)
    if q:
        kw = q.strip().lower()
        if kw:
            out = [
                o for o in out
                if any(
                    kw in str(o.get(k) or "").lower()
                    for k in ("code", "material_code", "material", "spec", "project", "project_name",
                              "customer_code", "reason_code", "holder", "user", "requisition_no", "erp_doc_no", "location")
                )
            ]
    if status == "active":
        out = [o for o in out if o["status"] not in ("S6", "S7", "VOID")]
    elif status == "in_use":
        out = [o for o in out if o["status"] in ("S1", "S2", "S3", "S4")]
    elif status:
        out = [o for o in out if o["status"] == status]
    return out


@router.get("/lines/by-code/{code}")
async def line_by_code(code: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    code = code.strip()
    line = await db.scalar(select(LedgerLine).where(LedgerLine.code == code))
    mc = await db.scalar(select(MaterialCode).where(MaterialCode.code == code))
    if mc is not None and mc.replaced:
        raise BizError(f"物料码 {code} 已拆分替换（B4），不能再扫；请扫新码")
    if line is None:
        pending = await _pending_sign_by_barcode(db, user, code)
        if pending is not None:
            d = await line_out(db, pending, user, full=True)
            d["sign_code"] = code
            return d
        raise BizError(f"未找到物料码 {code}")
    if not await can_view_line(db, user, line):
        raise forbid("无权查看该物料")
    return await line_out(db, line, user, full=True)


@router.get("/lines/{lid}")
async def get_line(lid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await line_out(db, await _line(db, user, lid), user, full=True)


class BatchDeleteLinesIn(BaseModel):
    ids: list[int]
    reason: str = ""


@router.post("/lines/batch-delete")
async def batch_delete_lines(
    body: BatchDeleteLinesIn,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await ledger.admin_delete_lines(db, user, body.ids, body.reason)


@router.delete("/lines/{lid}")
async def delete_line(
    lid: int,
    reason: str = "",
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if not is_admin(user):
        raise forbid("仅系统管理员可删除领用台账行")
    line = await get_or_404(db, LedgerLine, lid, "领用行")
    return await ledger.admin_delete_lines(db, user, [line.id], reason)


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
async def sign(lid: int, body: SignIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    lines = await lineops.sign(db, line, user, await check_photos(db, body.photos, user), body.codes, note=body.note)
    return await _done(
        db,
        user,
        line,
        {"lines": [{"id": l.id, "code": l.code, "qty": s(l.qty)} for l in lines]} if len(lines) > 1 else None,
    )


@router.post("/lines/batch-sign")
async def batch_sign(body: BatchSignIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    for lid in body.line_ids:
        await _line(db, user, lid)
    lines = await lineops.batch_sign(db, body.line_ids, user, await check_photos(db, body.photos, user), body.codes, note=body.note)
    await db.flush()
    return {"signed": len(lines), "lines": [{"id": l.id, "code": l.code, "qty": s(l.qty)} for l in lines]}


@router.post("/lines/batch-destination")
async def register_batch_destination(
    body: batch_destination.BatchDestinationIn,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    await batch_destination.register(db, user, body)
    return {"processed": len(body.items)}


@router.get("/wms/barcodes/{code}")
async def wms_barcode(code: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not wms.enabled():
        raise BizError("未配置仓储接口")
    code = code.strip()
    bc = await wms.lookup(code)
    if bc is None:
        raise BizError(f"仓储系统查不到条码 {code}")
    d = bc.as_dict()
    d["used"] = await db.scalar(select(MaterialCode.id).where(MaterialCode.code == code)) is not None
    return d


@router.post("/lines/{lid}/consume")
async def consume(lid: int, body: ConsumeIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.consume(
        db, line, user, body.qty, body.dest, body.is_loss, body.loss_reason, body.note,
        await check_photos(db, body.photos, user), ship_no=body.ship_no, location_id=body.location_id,
    )
    return await _done(db, user, line)


@router.post("/lines/{lid}/split")
async def split(lid: int, body: SplitIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    res = await lineops.split(
        db, line, user, body.pieces, body.loss_qty, body.loss_reason, body.note, await check_photos(db, body.photos, user)
    )
    return await _done(db, user, line, res)


@router.post("/lines/{lid}/hold")
async def hold(lid: int, body: LocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.hold(
        db, line, user, body.location_id, body.note, await check_photos(db, body.photos, user),
        dest=body.dest, location_text=body.location_text,
    )
    return await _done(db, user, line)


@router.post("/lines/{lid}/move")
async def move(lid: int, body: LocIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.move(
        db, line, user, body.location_id, body.note, await check_photos(db, body.photos, user),
        location_text=body.location_text,
    )
    return await _done(db, user, line)


@router.post("/lines/{lid}/transfer")
async def transfer(lid: int, body: TransferIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.transfer_request(db, line, user, body.to_user_id, body.reason, body.external_name)
    return await _done(db, user, line)


@router.post("/transfers/{eid}/assign")
async def transfer_assign(eid: int, to_user_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await get_or_404(db, Event, eid, "转交")
    await lineops.transfer_assign(db, ev, user, to_user_id)
    return await _done(db, user, await db.get(LedgerLine, ev.line_id))


@router.post("/transfers/{eid}/cancel")
async def transfer_cancel(eid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await get_or_404(db, Event, eid, "转交")
    await lineops.transfer_cancel(db, ev, user)
    return await _done(db, user, await db.get(LedgerLine, ev.line_id))


@router.get("/transfers/external")
async def external_transfers(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "transfer:assign")
    out = []
    for e in (
        await db.scalars(
            select(Event).where(Event.etype == "TRANSFER_REQ", Event.status == "PENDING", Event.to_user_id.is_(None)).order_by(Event.id)
        )
    ).all():
        line = await db.get(LedgerLine, e.line_id)
        if not line:
            continue
        d = await line_out(db, line, user)
        out.append({"event_id": e.id, "external": (e.extra or {}).get("external"), "reason": e.reason,
                    "created_at": s(e.created_at), "line": d})
    return out


@router.post("/events/{eid}/conclusion")
async def conclusion(eid: int, body: ConclusionIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await get_or_404(db, Event, eid, "事件")
    line = await _line(db, user, ev.line_id)
    await lineops.conclusion(db, ev, user, body.text, await check_photos(db, body.photos, user) if body.photos else None)
    return await _done(db, user, line)


@router.get("/scan/{code:path}")
async def scan(code: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await scansvc.resolve(db, user, code, format_line=line_out)


@router.get("/transfers/{eid}")
async def transfer_detail(eid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await get_or_404(db, Event, eid, "转交")
    if ev.etype != "TRANSFER_REQ":
        raise BizError("该事件不是转交申请")
    line = await get_or_404(db, LedgerLine, ev.line_id, "领用行")
    allowed = (
        ev.to_user_id == user.id
        or ev.holder_id == user.id
        or (not user.clearance_only and ev.operator_id == user.id)
        or is_admin(user)
        or has_perm(user, "transfer:assign")
        or await can_view_line(db, user, line)
    )
    if not allowed:
        raise forbid("无权查看该转交记录")
    mat = await db.get(Material, line.material_id)
    proj = await db.get(Project, line.project_id)
    from_u = await db.get(User, ev.holder_id)
    to_u = await db.get(User, ev.to_user_id) if ev.to_user_id else None
    calc = (await ledger.load(db, [line]))[line.id]
    return {
        "id": ev.id,
        "line_id": line.id,
        "code": line.code,
        "material_code": mat.code if mat else None,
        "material": mat.name if mat else None,
        "spec": mat.spec if mat else None,
        "unit": mat.unit if mat else "",
        "project": proj.code if proj else None,
        "project_name": proj.name if proj else None,
        "balance": s(calc.balance),
        "from_user": from_u.name if from_u else None,
        "to_user": to_u.name if to_u else ((ev.extra or {}).get("external") or None),
        "to_user_id": ev.to_user_id,
        "reason": ev.reason,
        "status": ev.status,
        "created_at": s(ev.created_at),
        "can_decide": ev.status == "PENDING" and ev.to_user_id == user.id,
        "can_accept": ev.status == "PENDING" and ev.to_user_id == user.id and not user.clearance_only,
    }


@router.post("/transfers/{eid}/decide")
async def transfer_decide(eid: int, accept: bool, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await get_or_404(db, Event, eid, "转交")
    await lineops.transfer_decide(db, ev, user, accept)
    line = await db.get(LedgerLine, ev.line_id)
    return await _done(db, user, line)


@router.post("/lines/{lid}/return")
async def return_(lid: int, body: QtyIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.return_(db, line, user, body.qty, body.note, await check_photos(db, body.photos, user))
    return await _done(db, user, line)


@router.post("/lines/{lid}/scrap")
async def scrap(lid: int, body: ScrapIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.scrap(db, line, user, body.mode, body.qty, body.reason, body.box, body.note, await check_photos(db, body.photos, user))
    return await _done(db, user, line)


@router.post("/lines/{lid}/qconfirm")
async def qconfirm(lid: int, body: PhotoIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.quarter_confirm(db, line, user, body.note, await check_photos(db, body.photos, user))
    return await _done(db, user, line)


@router.post("/lines/{lid}/renew")
async def renew(lid: int, body: RenewIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.renew_request(db, line, user, body.months, body.reason)
    return await _done(db, user, line)


@router.post("/lines/{lid}/due-change")
async def due_change(lid: int, body: DueIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.due_change_request(db, line, user, body.new_date, body.reason)
    return await _done(db, user, line)


@router.post("/lines/{lid}/unlock")
async def unlock(lid: int, body: UnlockIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    line = await _line(db, user, lid)
    await lineops.unlock_line(db, line, user, body.reason)
    return await _done(db, user, line)


@router.get("/line-requests")
async def line_requests(user: User = Depends(current_user), db: AsyncSession = Depends(get_db), scope: str = "approve"):
    """默认仅列本人可审核项。管理员管理待审申请时仍须逐单判断审核资格。"""
    manage = scope == "manage"
    roster = await ApprovalRoster.load(db)
    eligible = user.id in roster.eligible and not user.clearance_only
    if manage and not (eligible and is_admin(user)):
        raise forbid("仅在岗系统管理员可管理全部延期申请")
    if not eligible:
        return []
    out = []
    for e, line in await db.execute(assignments.pending_line_requests()):
        can_approve = assignments.line_plan(roster, line, e).capacity(user) is not None
        if not can_approve and not manage:
            continue
        op_user = roster.users.get(e.operator_id)
        holder = roster.users.get(line.holder_id)
        out.append({
            "id": e.id, "etype": e.etype, "line_id": line.id, "code": line.code, "reason": e.reason,
            "extra": e.extra, "holder_id": line.holder_id, "holder": holder.name if holder else "—",
            "operator_id": e.operator_id, "operator": op_user.name if op_user else "—", "created_at": s(e.created_at),
            "due_date": s(line.due_date), "can_approve": can_approve,
        })
    return out


@router.post("/line-requests/{eid}/decide")
async def line_request_decide(eid: int, body: DecideIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await lineops.line_request_decide(db, await get_or_404(db, Event, eid, "申请"), user, body.approve, body.note)
    await db.flush()
    await emit_line_changed(db, await db.get(LedgerLine, ev.line_id))
    return {"ok": True, "status": ev.status}


@router.delete("/line-requests/{eid}")
async def delete_line_request(eid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not is_admin(user):
        raise forbid("仅系统管理员可删除延期/续期申请")
    await ledger.admin_delete_line_request(db, user, await get_or_404(db, Event, eid, "延期/续期申请"))
    return {"ok": True}


@router.post("/reversals")
async def reversal_request(body: ReversalIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await lineops.reversal_request(db, await get_or_404(db, Event, body.event_id, "事件"), user, body.reason)
    return {"id": ev.id, "status": ev.status}


@router.get("/reversals")
async def reversals(status: str = "PENDING", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "reversal:view", "recon:close")
    rows = (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == status).order_by(Event.id.desc()))).all()
    out = []
    for e in rows:
        t = await db.get(Event, e.reverses_id)
        ln = await db.get(LedgerLine, e.line_id)
        if not t or not ln:
            continue
        op_user = await db.get(User, e.operator_id)
        out.append({
            "id": e.id, "line_id": e.line_id, "code": ln.code, "reason": e.reason,
            "target": {"id": t.id, "etype": lineops.etype_name(t.etype), "qty": s(t.qty), "at": s(t.created_at)},
            "operator_id": e.operator_id, "operator": op_user.name if op_user else "—",
            "status": e.status, "created_at": s(e.created_at),
            "can_review": lineops.can_review_reversal(e, user),
        })
    return out


@router.post("/reversals/{eid}/decide")
async def reversal_decide(eid: int, body: DecideIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ev = await lineops.reversal_decide(db, await get_or_404(db, Event, eid, "冲销"), user, body.approve, body.note)
    await emit_reversal_decided(db)
    await db.flush()
    await emit_line_changed(db, await db.get(LedgerLine, ev.line_id))
    return {"ok": True, "status": ev.status}


@router.delete("/reversals/{eid}")
async def delete_reversal(eid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not is_admin(user):
        raise forbid("仅系统管理员可删除冲销任务")
    await ledger.admin_delete_reversal(db, user, await get_or_404(db, Event, eid, "冲销记录"))
    return {"ok": True}

"""对账、差异池、月末关账与企微消息卡推送策略路由。"""
from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...db.models import ErpDoc, Material, ReconDiff, User
from ...platform import wecom
from ...platform.common import period_of
from ...platform.policies import require_perm
from ...platform.queries import list_period_closes
from .services import recon
from .services.recon import KIND_NAMES

router = APIRouter(prefix="/api")


@router.post("/recon/run")
def run_recon(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "recon:run")
    return recon.run(db)


@router.get("/recon/diffs")
def diffs(period: str = "", state: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "recon:view")
    stmt = select(ReconDiff).order_by(ReconDiff.id.desc())
    if period:
        stmt = stmt.where(ReconDiff.period == period)
    if state:
        stmt = stmt.where(ReconDiff.state == state)
    names = {u.id: u.name for u in db.scalars(select(User))}
    mats = {m.id: m for m in db.scalars(select(Material))}
    return [
        {
            "id": d.id, "key": d.key, "period": d.period, "kind": d.kind, "kind_name": KIND_NAMES.get(d.kind, d.kind),
            "erp_doc_no": d.erp_doc_no, "erp_line_no": d.erp_line_no, "line_id": d.line_id, "event_id": d.event_id,
            "material": (mats[d.material_id].name if d.material_id in mats else None),
            "erp_qty": s(d.erp_qty), "detail_qty": s(d.detail_qty), "diff": s(d.diff), "owner": names.get(d.owner_id),
            "owner_id": d.owner_id, "claimed_at": s(d.claimed_at), "reason_code": d.reason_code, "method": d.method,
            "method_ref": d.method_ref, "note": d.note, "state": d.state, "escalation": d.escalation,
            "created_at": s(d.created_at), "resolved_at": s(d.resolved_at),
        }
        for d in db.scalars(stmt)
    ]


@router.post("/recon/diffs/{did}/claim")
def claim(did: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    recon.claim(db, user, get_or_404(db, ReconDiff, did, "差异"))
    return {"ok": True}


class ResolveIn(BaseModel):
    reason_code: str
    method: str
    ref: str | None = None
    note: str | None = None


@router.post("/recon/diffs/{did}/resolve")
def resolve(did: int, body: ResolveIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = recon.resolve(db, user, get_or_404(db, ReconDiff, did, "差异"), body.reason_code, body.method, body.ref, body.note)
    return {"ok": True, "state": d.state}


@router.get("/recon/summary")
def recon_summary(period: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "recon:view")
    return recon.summary(db, period)


@router.get("/recon/periods")
def periods(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = list_period_closes(db)
    diff_periods = set(db.scalars(select(ReconDiff.period).distinct()))
    unposted_by_period: dict[str, int] = {}
    posted_by_period: dict[str, int] = {}
    for doc in db.scalars(select(ErpDoc).where(ErpDoc.doc_type != "TZ")):
        if not doc.erp_approved:
            continue
        dp = period_of(doc.doc_date)
        if doc.posted:
            posted_by_period[dp] = posted_by_period.get(dp, 0) + 1
        else:
            unposted_by_period[dp] = unposted_by_period.get(dp, 0) + 1
    cur = clock.today()
    months = set(diff_periods) | set(rows) | set(unposted_by_period) | set(posted_by_period)
    for i in range(1, 4):
        y, m = cur.year, cur.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        months.add(f"{y}-{m:02d}")
    out = []
    for p in sorted(months, reverse=True):
        open_cnt = len([d for d in db.scalars(select(ReconDiff).where(ReconDiff.period == p, ReconDiff.diff != 0))])
        pc = rows.get(p)
        out.append({
            "period": p, "closed": bool(pc and pc.get("closed")),
            "closed_at": pc.get("closed_at") if pc else None, "open_diffs": open_cnt,
            "unposted_docs": unposted_by_period.get(p, 0),
            "posted_docs": posted_by_period.get(p, 0),
        })
    return out


@router.post("/recon/close/{period}")
def close(period: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pc = recon.close_period(db, user, period)
    return {"period": pc["period"], "closed": pc["closed"]}


@router.get("/recon/card-push/settings")
def get_recon_card_push_settings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "recon:view")
    return wecom.recon_card_status(db)


@router.put("/recon/card-push/settings")
def save_recon_card_push_settings(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    wecom.save_recon_card_config(db, user.id, body)
    return wecom.recon_card_status(db)


@router.post("/recon/card-push/preview")
def preview_recon_card_push(
    body: dict | None = Body(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    draft = body if isinstance(body, dict) and body else None
    return wecom.preview_recon_card_digest(db, draft_config=draft)


@router.post("/recon/card-push/send-now")
def send_recon_card_push_now(
    body: dict | None = Body(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    draft = body if isinstance(body, dict) and body else None
    result = wecom.send_recon_card_digest(db, force=True, draft_config=draft)
    return {"result": result, "status": wecom.recon_card_status(db)}


@router.get("/wecom/card-policy")
def get_wecom_card_policy(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    return wecom.card_policy_status(db)


@router.put("/wecom/card-policy")
def save_wecom_card_policy(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    return wecom.save_card_policy(db, user.id, body)


@router.post("/wecom/card-policy/preview")
def preview_wecom_card_policy(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    channel = str((body or {}).get("channel") or "").strip()
    draft = body.get("config") if isinstance(body.get("config"), dict) and body.get("config") else None
    return wecom.preview_card_policy_digest(db, channel, draft_config=draft)


@router.post("/wecom/card-policy/send-now")
def send_wecom_card_policy_now(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    channel = str((body or {}).get("channel") or "").strip()
    draft = body.get("config") if isinstance(body.get("config"), dict) and body.get("config") else None
    result = wecom.send_card_policy_digest(db, channel, force=True, draft_config=draft)
    return {"result": result, "status": wecom.card_policy_status(db)}


@router.post("/wecom/card-policy/clear-queue")
def clear_wecom_card_policy_queue(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    cleanup = wecom.clear_card_policy_queue(db)
    return {"cleanup": cleanup, "status": wecom.card_policy_status(db)}

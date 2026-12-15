"""对账、差异池、月末关账与企微消息卡推送策略路由。"""
from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, ReconDiff, User
from ...platform import wecom
from ...platform.common import period_of
from ...platform.policies import require_perm
from ...platform.queries import doc_source_scopes, list_period_closes, resolve_erp_line_sources
from .services import recon
from .services.recon import KIND_NAMES

router = APIRouter(prefix="/api")


@router.post("/recon/run")
async def run_recon(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "recon:run")
    return await recon.run(db)


@router.get("/recon/diffs")
async def diffs(period: str = "", state: str = "", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "recon:view")
    stmt = select(ReconDiff).order_by(ReconDiff.id.desc())
    if period:
        stmt = stmt.where(ReconDiff.period == period)
    if state:
        stmt = stmt.where(ReconDiff.state == state)
    names = {u.id: u.name for u in (await db.scalars(select(User))).all()}
    mats = {m.id: m for m in (await db.scalars(select(Material))).all()}
    diff_rows = list((await db.scalars(stmt)).all())
    erp_line_ids = [
        int(d.key.split(":", 1)[1])
        for d in diff_rows
        if d.key and d.key.startswith("ERP:") and d.key.split(":", 1)[1].isdigit()
    ]
    erp_lines = (
        {ln.id: ln for ln in (await db.scalars(select(ErpLine).where(ErpLine.id.in_(erp_line_ids)))).all()}
        if erp_line_ids else {}
    )
    line_sources = await resolve_erp_line_sources(db, list(erp_lines.values())) if erp_lines else {}
    ledger_ids = sorted({d.line_id for d in diff_rows if d.line_id})
    ledgers = (
        {ll.id: ll for ll in (await db.scalars(select(LedgerLine).where(LedgerLine.id.in_(ledger_ids)))).all()}
        if ledger_ids else {}
    )
    out = []
    for d in diff_rows:
        eln_id = int(d.key.split(":", 1)[1]) if d.key and d.key.startswith("ERP:") and d.key.split(":", 1)[1].isdigit() else None
        sinfo = line_sources.get(eln_id) if eln_id else None
        ll = ledgers.get(d.line_id) if d.line_id else None
        holder = names.get(ll.holder_id) if ll else (sinfo["ledger_lines"][0]["holder"] if sinfo and sinfo.get("ledger_lines") else None)
        out.append({
            "id": d.id, "key": d.key, "period": d.period, "kind": d.kind, "kind_name": KIND_NAMES.get(d.kind, d.kind),
            "erp_doc_no": d.erp_doc_no, "erp_line_no": d.erp_line_no, "line_id": d.line_id, "event_id": d.event_id,
            "src_bill_no": sinfo.get("src_bill_no") if sinfo else None,
            "src_line_no": sinfo.get("src_line_no") if sinfo else None,
            "holder": holder,
            "material": (mats[d.material_id].name if d.material_id in mats else None),
            "erp_qty": s(d.erp_qty), "detail_qty": s(d.detail_qty), "diff": s(d.diff), "owner": names.get(d.owner_id),
            "owner_id": d.owner_id, "claimed_at": s(d.claimed_at), "reason_code": d.reason_code, "method": d.method,
            "method_ref": d.method_ref, "note": d.note, "state": d.state, "escalation": d.escalation,
            "created_at": s(d.created_at), "resolved_at": s(d.resolved_at),
        })
    return out


@router.post("/recon/diffs/{did}/claim")
async def claim(did: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await recon.claim(db, user, await get_or_404(db, ReconDiff, did, "差异"))
    return {"ok": True}


class ResolveIn(BaseModel):
    reason_code: str
    method: str
    ref: str | None = None
    note: str | None = None


@router.post("/recon/diffs/{did}/resolve")
async def resolve(did: int, body: ResolveIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    d = await recon.resolve(db, user, await get_or_404(db, ReconDiff, did, "差异"), body.reason_code, body.method, body.ref, body.note)
    return {"ok": True, "state": d.state}


@router.get("/recon/summary")
async def recon_summary(period: str = "", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "recon:view")
    return await recon.summary(db, period)


@router.get("/recon/periods")
async def periods(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = await list_period_closes(db)
    diff_periods = set((await db.scalars(select(ReconDiff.period).distinct())).all())
    unposted_by_period: dict[str, int] = {}
    posted_by_period: dict[str, int] = {}
    approved_docs = [
        doc for doc in (await db.scalars(select(ErpDoc).where(ErpDoc.doc_type != "TZ"))).all()
        if doc.erp_approved
    ]
    scopes = await doc_source_scopes(db, approved_docs) if approved_docs else {}
    for doc in approved_docs:
        if scopes[doc.id]["history_source_only"]:
            continue
        dp = period_of(doc.doc_date)
        if doc.posted:
            posted_by_period[dp] = posted_by_period.get(dp, 0) + 1
        else:
            unposted_by_period[dp] = unposted_by_period.get(dp, 0) + 1
    pending_rev_by_period: dict[str, int] = {}
    for rv in (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == "PENDING"))).all():
        target_ev = await db.get(Event, rv.reverses_id)
        if target_ev and target_ev.created_at:
            rp = period_of(target_ev.created_at)
            pending_rev_by_period[rp] = pending_rev_by_period.get(rp, 0) + 1
    cur = clock.today()
    cur_period = period_of(cur)
    months = set(diff_periods) | set(rows) | set(unposted_by_period) | set(posted_by_period) | set(pending_rev_by_period)
    for i in range(1, 4):
        y, m = cur.year, cur.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        months.add(f"{y}-{m:02d}")
    out = []
    for p in sorted(months, reverse=True):
        open_cnt = len((await db.scalars(select(ReconDiff).where(ReconDiff.period == p, ReconDiff.diff != 0))).all())
        pc = rows.get(p)
        rev_cnt = pending_rev_by_period.get(p, 0)
        unpost_cnt = unposted_by_period.get(p, 0)
        out.append({
            "period": p, "closed": bool(pc and pc.get("closed")),
            "closed_at": pc.get("closed_at") if pc else None, "open_diffs": open_cnt,
            "pending_reversals": rev_cnt,
            "unposted_docs": unpost_cnt,
            "posted_docs": posted_by_period.get(p, 0),
            "is_current_or_future": p >= cur_period,
        })
    return out


@router.post("/recon/close/{period}")
async def close(period: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    pc = await recon.close_period(db, user, period)
    return {"period": pc["period"], "closed": pc["closed"]}


@router.get("/recon/card-push/settings")
async def get_recon_card_push_settings(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "recon:view")
    return await wecom.recon_card_status(db)


@router.put("/recon/card-push/settings")
async def save_recon_card_push_settings(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    await wecom.save_recon_card_config(db, user.id, body)
    return await wecom.recon_card_status(db)


@router.post("/recon/card-push/preview")
async def preview_recon_card_push(
    body: dict | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    draft = body if isinstance(body, dict) and body else None
    return await wecom.preview_recon_card_digest(db, draft_config=draft)


@router.post("/recon/card-push/send-now")
async def send_recon_card_push_now(
    body: dict | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    draft = body if isinstance(body, dict) and body else None
    result = await wecom.send_recon_card_digest(db, force=True, draft_config=draft)
    return {"result": result, "status": await wecom.recon_card_status(db)}


@router.get("/wecom/card-policy")
async def get_wecom_card_policy(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    return await wecom.card_policy_status(db)


@router.put("/wecom/card-policy")
async def save_wecom_card_policy(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    return await wecom.save_card_policy(db, user.id, body)


@router.post("/wecom/card-policy/preview")
async def preview_wecom_card_policy(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    channel = str((body or {}).get("channel") or "").strip()
    draft = body.get("config") if isinstance(body.get("config"), dict) and body.get("config") else None
    return await wecom.preview_card_policy_digest(db, channel, draft_config=draft)


@router.post("/wecom/card-policy/send-now")
async def send_wecom_card_policy_now(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    channel = str((body or {}).get("channel") or "").strip()
    draft = body.get("config") if isinstance(body.get("config"), dict) and body.get("config") else None
    result = await wecom.send_card_policy_digest(db, channel, force=True, draft_config=draft)
    return {"result": result, "status": await wecom.card_policy_status(db)}


@router.post("/wecom/card-policy/clear-queue")
async def clear_wecom_card_policy_queue(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    cleanup = await wecom.clear_card_policy_queue(db)
    return {"cleanup": cleanup, "status": await wecom.card_policy_status(db)}

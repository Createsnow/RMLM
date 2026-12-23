"""单据对账、逐单关账、月末总关账与企微消息卡推送策略路由。"""
from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...core import clock
from ...db.models import DocRecon, Event, User
from ...platform import wecom
from ...platform.wecom.send_review import require_send_review
from ...platform.common import period_of
from ...platform.policies import require_perm
from ...platform.queries import list_period_closes
from .services import recon

router = APIRouter(prefix="/api")


@router.post("/recon/run")
async def run_recon(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "recon:run")
    return await recon.run(db)


@router.get("/recon/summary")
async def recon_summary(
    period: str = "",
    scope: str = "",
    skip_sync: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await recon.summary(db, user, period=period, scope=scope, skip_sync=skip_sync)


@router.get("/recon/docs")
async def list_recon_docs(
    scope: str = "",
    period: str = "",
    state: str = "",
    check_status: str = "",
    owner_id: int | None = None,
    record_id: int | None = None,
    only_issues: bool = False,
    unclosed: bool = False,
    q: str = "",
    skip_sync: bool = False,
    page: int | None = None,
    page_size: int = 50,
    include_summary: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await recon.list_doc_recons(
        db,
        user,
        scope=scope,
        period=period,
        state=state,
        check_status=check_status,
        owner_id=owner_id,
        record_id=record_id,
        only_issues=only_issues,
        unclosed=unclosed,
        q=q,
        skip_sync=skip_sync,
        page=page,
        page_size=page_size,
        include_summary=include_summary,
    )


class NoteIn(BaseModel):
    note: str | None = None


class BatchCloseIn(BaseModel):
    ids: list[int]
    note: str | None = None


@router.post("/recon/docs/{rid}/claim")
async def claim_recon_doc(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rec = await recon.claim_doc(db, user, await get_or_404(db, DocRecon, rid, "对账单据"))
    return {"ok": True, "id": rec.id, "owner_id": rec.owner_id}


@router.post("/recon/docs/{rid}/confirm")
async def confirm_recon_doc(
    rid: int,
    body: NoteIn | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    rec = await recon.confirm_doc(db, user, await get_or_404(db, DocRecon, rid, "对账单据"), body.note if body else None)
    return {"ok": True, "id": rec.id, "state": rec.state}


@router.post("/recon/docs/{rid}/unconfirm")
async def unconfirm_recon_doc(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rec = await recon.unconfirm_doc(db, user, await get_or_404(db, DocRecon, rid, "对账单据"))
    return {"ok": True, "id": rec.id, "state": rec.state}


@router.post("/recon/docs/{rid}/close")
async def close_recon_doc(
    rid: int,
    body: NoteIn | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    rec = await recon.close_doc(db, user, await get_or_404(db, DocRecon, rid, "对账单据"), body.note if body else None)
    return {"ok": True, "id": rec.id, "state": rec.state}


@router.post("/recon/docs/close-batch")
async def close_recon_docs_batch(
    body: BatchCloseIn,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    closed = await recon.close_docs_batch(db, user, body.ids, body.note)
    return {"ok": True, "count": len(closed)}


@router.post("/recon/docs/{rid}/reopen")
async def reopen_recon_doc(
    rid: int,
    body: NoteIn | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    rec = await recon.reopen_doc(db, user, await get_or_404(db, DocRecon, rid, "对账单据"), body.note if body else None)
    return {"ok": True, "id": rec.id, "state": rec.state}


@router.get("/recon/periods")
async def periods(skip_sync: bool = False, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "recon:view")
    if not skip_sync:
        await recon.run(db)
    rows = await list_period_closes(db)
    all_recs = list((await db.scalars(recon.managed_records())).all())
    by_period: dict[str, list[DocRecon]] = {}
    for r in all_recs:
        by_period.setdefault(r.period, []).append(r)

    pending_rev_by_period: dict[str, int] = {}
    for rv in (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == "PENDING"))).all():
        target_ev = await db.get(Event, rv.reverses_id)
        if target_ev and target_ev.created_at:
            rp = period_of(target_ev.created_at)
            pending_rev_by_period[rp] = pending_rev_by_period.get(rp, 0) + 1

    cur = clock.today()
    cur_period = period_of(cur)
    months = set(by_period) | set(rows) | set(pending_rev_by_period)
    for i in range(1, 4):
        y, m = cur.year, cur.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        months.add(f"{y}-{m:02d}")

    out = []
    for p in sorted(months, reverse=True):
        precs = by_period.get(p, [])
        pc = rows.get(p)
        closed_cnt = sum(1 for r in precs if r.state == "CLOSED")
        unclosed_cnt = len(precs) - closed_cnt
        out.append({
            "period": p,
            "closed": bool(pc and pc.get("closed")),
            "closed_at": pc.get("closed_at") if pc else None,
            "total_docs": len(precs),
            "matched_docs": sum(1 for r in precs if r.check_status == "MATCHED"),
            "issue_docs": sum(1 for r in precs if r.issue_count > 0),
            "pending_confirm_docs": sum(1 for r in precs if r.state == "PENDING"),
            "pending_close_docs": sum(1 for r in precs if r.state == "CONFIRMED"),
            "closed_docs": closed_cnt,
            "unclosed_docs": unclosed_cnt,
            "pending_reversals": pending_rev_by_period.get(p, 0),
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
    return await wecom.preview_recon_card_digest(db, draft_config=draft, reviewer_id=user.id)


@router.post("/recon/card-push/send-now")
async def send_recon_card_push_now(
    body: dict | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    token = require_send_review(body or {}, user.id)
    draft = {k: v for k, v in body.items() if k not in {"confirm_token", "confirm_manual"}}
    result = await wecom.send_recon_card_digest(db, force=True, draft_config=draft or None, confirm_token=token)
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
    return await wecom.preview_card_policy_digest(db, channel, draft_config=draft, reviewer_id=user.id)


@router.post("/wecom/card-policy/send-now")
async def send_wecom_card_policy_now(
    body: dict = Body(...),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    channel = str((body or {}).get("channel") or "").strip()
    draft = body.get("config") if isinstance(body.get("config"), dict) and body.get("config") else None
    token = require_send_review(body, user.id)
    result = await wecom.send_card_policy_digest(db, channel, force=True, draft_config=draft, confirm_token=token)
    return {"result": result, "status": await wecom.card_policy_status(db)}


@router.post("/wecom/card-policy/save-impact")
async def preview_save_impact(
    body: dict = Body(...), user: User = Depends(current_user), db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:sync_settings")
    return await wecom.clear_card_policy_queue(db, draft=body)


@router.post("/wecom/card-policy/clear-queue")
async def clear_wecom_card_policy_queue(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    cleanup = await wecom.clear_card_policy_queue(db)
    return {"cleanup": cleanup, "status": await wecom.card_policy_status(db)}

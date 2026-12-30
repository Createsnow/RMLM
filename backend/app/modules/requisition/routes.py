"""领料申请与审核模块路由。"""
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...core.errors import BizError, forbid
from ...db.models import LedgerLine, Project, Requisition, Todo, User
from ...platform.hooks import emit_recon_refresh
from ...platform.policies import is_admin, require_perm, visible_user_ids
from ...platform.policies.approval import ApprovalRoster
from ...platform.queries import pending_issue_request_ids
from ...schemas import BatchIdsIn, DecideIn
from .serializers import req_out, reqs_out
from .services import requisition as reqsvc
from .services.push_preview import preview_flow

router = APIRouter(prefix="/api")


class ReqItemIn(BaseModel):
    material_id: int | None = None
    qty: float | None = None


class ReqIn(BaseModel):
    project_id: int | None = None
    customer_code: str | None = None
    reason_code: str | None = None
    remark: str | None = None
    expected_return: date | str | None = None
    long_cycle: bool = False
    long_cycle_months: int | None = None
    user_id: int | None = None
    items: list[ReqItemIn] = []


@router.get("/wecom/card-policy/flow-preview")
async def wecom_flow_preview(no: str = "", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    return await preview_flow(db, no)


@router.post("/requisitions")
async def create_req(body: ReqIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.create(db, user, body.model_dump())
    return await req_out(db, r, viewer=user)


@router.get("/requisitions")
async def list_reqs(
    scope: str = "mine",
    status: str = "",
    q: str = "",
    pending_only: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    roster = None
    stmt = select(Requisition)
    if user.clearance_only:
        # 先施加本人范围，避免曾经代申请或审核的记录绕过清零限制。
        stmt = stmt.where(Requisition.user_id == user.id)
        if scope in ("approve", "approved_by_me"):
            return []
    if scope == "mine":
        stmt = stmt.where(or_(Requisition.user_id == user.id, Requisition.created_by == user.id))
    elif scope == "manage":
        roster = await ApprovalRoster.load(db)
        if not is_admin(user) or user.id not in roster.eligible:
            raise forbid("仅系统管理员可管理全部待审申请")
        stmt = stmt.where(Requisition.status == "PENDING")
    elif scope == "approve":
        roster = await ApprovalRoster.load(db)
        if user.id not in roster.eligible:
            return []
        stmt = stmt.where(Requisition.status == "PENDING", Requisition.user_id != user.id,
                          Requisition.created_by != user.id)
    elif scope == "approved_by_me":
        stmt = stmt.where(Requisition.decided_by == user.id, Requisition.status != "PENDING")
    elif scope == "issue":
        require_perm(user, "issue:view")
        stmt = stmt.where(Requisition.status == "APPROVED")
    else:
        ids = await visible_user_ids(db, user)
        if ids is not None:
            stmt = stmt.where(Requisition.user_id.in_(ids))
    if status:
        stmt = stmt.where(Requisition.status == status)
    if q and q.strip():
        like = f"%{q.strip()}%"
        proj_ids = select(Project.id).where(or_(Project.code.like(like), Project.name.like(like)))
        user_ids = select(User.id).where(or_(User.name.like(like), User.username.like(like)))
        stmt = stmt.where(
            or_(
                Requisition.no.like(like),
                Requisition.customer_code.like(like),
                Requisition.remark.like(like),
                Requisition.project_id.in_(proj_ids),
                Requisition.user_id.in_(user_ids),
            )
        )
    if scope == "approve":
        # 同一使用人的单据可能有不同的代提人、重提人及升级状态。逐单判权后再截取 300 条。
        candidates = stmt.with_only_columns(
            Requisition.id, Requisition.status, Requisition.user_id, Requisition.created_by,
            Requisition.escalation, Requisition.logs,
        ).order_by(Requisition.id.desc()).execution_options(yield_per=300)
        stream = await db.stream(candidates)
        ids = []
        try:
            async for candidate in stream:
                if reqsvc.current_capacity(roster, user, candidate):
                    ids.append(candidate.id)
                    if len(ids) == 300:
                        break
        finally:
            await stream.close()
        if not ids:
            return []
        rows = list(await db.scalars(stmt.where(Requisition.id.in_(ids)).order_by(Requisition.id.desc())))
    elif scope == "manage":
        rows = list(await db.scalars(stmt.order_by(Requisition.id.desc())))
    elif scope == "issue" and pending_only:
        stmt = stmt.where(Requisition.id.in_(pending_issue_request_ids()))
        rows = list((await db.scalars(stmt.order_by(Requisition.id.desc()))).all())
    elif scope == "issue":
        recent = list((await db.scalars(stmt.order_by(Requisition.id.desc()).limit(300))).all())
        recent_ids = {r.id for r in recent}
        open_issue_ids = select(Todo.ref_id).where(
            Todo.ref_type == "req", Todo.kind == "ISSUE", Todo.state == "OPEN", Todo.ref_id.is_not(None)
        )
        unsigned_ids = select(LedgerLine.requisition_id).where(
            LedgerLine.level == 1, LedgerLine.signed.is_(False), LedgerLine.voided.is_(False)
        )
        any_line_ids = select(LedgerLine.requisition_id)
        active_stmt = stmt.where(
            or_(
                Requisition.id.in_(open_issue_ids),
                Requisition.id.in_(unsigned_ids),
                Requisition.id.not_in(any_line_ids),
                Requisition.issue_claimed_by.is_not(None),
            )
        )
        if recent_ids:
            active_stmt = active_stmt.where(Requisition.id.not_in(recent_ids))
        extra = list((await db.scalars(active_stmt.order_by(Requisition.id.desc()))).all())
        rows = sorted([*recent, *extra], key=lambda r: r.id, reverse=True)
    elif scope == "approved_by_me":
        rows = list((await db.scalars(stmt.order_by(Requisition.decided_at.desc(), Requisition.id.desc()).limit(200))).all())
    else:
        rows = list((await db.scalars(stmt.order_by(Requisition.id.desc()).limit(300))).all())
    return await reqs_out(db, rows, viewer=user, roster=roster)


@router.post("/requisitions/batch-delete")
async def batch_delete_reqs(body: BatchIdsIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rids = list(dict.fromkeys(body.ids))
    if not rids:
        raise BizError("请先选择要删除的申请")
    deleted = 0
    deleted_lines = 0
    deleted_events = 0
    deleted_allocs = 0
    skipped: list[dict] = []
    admin = is_admin(user)
    for rid in rids:
        r = await db.get(Requisition, rid)
        if not r:
            continue
        if not reqsvc.can_manage(user, r):
            skipped.append({"id": r.id, "reason": "无权删除该申请"})
            continue
        if not admin:
            if await reqsvc.has_lines(db, r):
                skipped.append({"id": r.id, "no": r.no, "reason": "已生成领用行（已开单）"})
                continue
            if r.status == "APPROVED":
                skipped.append({"id": r.id, "no": r.no, "reason": "已通过审核，请先退单打回后再删除"})
                continue
        stats = await reqsvc.delete(db, user, r, refresh_recon=False)
        deleted += 1
        deleted_lines += int(stats.get("deleted_lines") or 0)
        deleted_events += int(stats.get("deleted_events") or 0)
        deleted_allocs += int(stats.get("deleted_allocs") or 0)
    if deleted_lines > 0:
        await emit_recon_refresh(db)
    out = {"deleted": deleted, "skipped": skipped}
    if deleted_lines > 0:
        out.update({
            "deleted_lines": deleted_lines,
            "deleted_events": deleted_events,
            "deleted_allocs": deleted_allocs,
        })
    return out


@router.get("/requisitions/{rid}")
async def get_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await get_or_404(db, Requisition, rid, "申请")
    if user.clearance_only and r.user_id != user.id:
        raise forbid()
    ids = await visible_user_ids(db, user)
    if ids is not None and r.user_id not in ids and r.created_by != user.id:
        # 委托只覆盖当下待审的申请，不延伸到原主审的全部历史。
        if r.status == "PENDING":
            if await reqsvc.approver_capacity(db, user, r) is None:
                raise forbid()
        elif r.decided_by != user.id:
            raise forbid()
    return await req_out(db, r, viewer=user, detail=True)


@router.put("/requisitions/{rid}")
async def update_req(rid: int, body: ReqIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.update(db, user, await get_or_404(db, Requisition, rid, "申请"), body.model_dump())
    return await req_out(db, r, viewer=user, detail=True)


@router.delete("/requisitions/{rid}")
async def delete_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    stats = await reqsvc.delete(db, user, await get_or_404(db, Requisition, rid, "申请"))
    if stats.get("deleted_lines", 0) > 0:
        return {"ok": True, **stats}
    return {"ok": True}


@router.post("/requisitions/{rid}/decide")
async def decide_req(rid: int, body: DecideIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.decide(db, user, await get_or_404(db, Requisition, rid, "申请"), body.approve, body.note)
    return await req_out(db, r, viewer=user)


@router.post("/requisitions/{rid}/cancel")
async def cancel_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await reqsvc.cancel(db, user, await get_or_404(db, Requisition, rid, "申请"))
    return {"ok": True}


class IssueClaimIn(BaseModel):
    checked_claimant_id: int | None = None


@router.post("/requisitions/{rid}/issue-claim")
async def claim_issue_req(rid: int, body: IssueClaimIn | None = None,
                          user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.claim_issue(db, user, await get_or_404(db, Requisition, rid, "申请"),
                                 checked_claimant_id=body.checked_claimant_id if body else None)
    return await req_out(db, r, viewer=user, detail=True)


@router.post("/requisitions/{rid}/issue-release")
async def release_issue_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.release_issue(db, user, await get_or_404(db, Requisition, rid, "申请"))
    return await req_out(db, r, viewer=user, detail=True)


class ReturnReqIn(BaseModel):
    reason: str


@router.post("/requisitions/{rid}/return")
async def return_req(rid: int, body: ReturnReqIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.return_to_applicant(db, user, await get_or_404(db, Requisition, rid, "申请"), body.reason)
    return await req_out(db, r, viewer=user, detail=True)

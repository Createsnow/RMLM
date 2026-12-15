"""领料申请与审核模块路由。"""
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...core import clock
from ...core.errors import BizError, forbid
from ...db.models import Delegate, LedgerLine, Project, Requisition, Todo, User
from ...platform.policies import admin_bypasses_sod, has_perm, require_perm, visible_user_ids
from ...schemas import BatchIdsIn, DecideIn
from .serializers import req_out
from .services import requisition as reqsvc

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


async def _delegating_principals(db: AsyncSession, user: User) -> list[int]:
    t = clock.now()
    return list(
        (
            await db.scalars(
                select(Delegate.principal_id).where(
                    Delegate.agent_id == user.id, Delegate.start_at <= t, Delegate.end_at >= t
                )
            )
        ).all()
    )


@router.post("/requisitions")
async def create_req(body: ReqIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.create(db, user, body.model_dump())
    return await req_out(db, r, viewer=user)


@router.get("/requisitions")
async def list_reqs(
    scope: str = "mine",
    status: str = "",
    q: str = "",
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Requisition)
    if scope == "mine":
        stmt = stmt.where(or_(Requisition.user_id == user.id, Requisition.created_by == user.id))
    elif scope == "approve":
        if admin_bypasses_sod(user):
            stmt = stmt.where(Requisition.status == "PENDING")
        elif has_perm(user, "req:approve"):
            stmt = stmt.where(Requisition.status == "PENDING", Requisition.user_id != user.id)
        else:
            principals = [user.id] + await _delegating_principals(db, user)
            stmt = stmt.where(
                Requisition.status == "PENDING",
                or_(Requisition.approver_id.in_(principals), Requisition.escalated_to_id == user.id),
                Requisition.user_id != user.id,
            )
    elif scope == "approved_by_me":
        stmt = stmt.where(Requisition.decided_by == user.id)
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
    if scope == "issue":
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
    return [await req_out(db, r, viewer=user) for r in rows]


@router.post("/requisitions/batch-delete")
async def batch_delete_reqs(body: BatchIdsIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rids = list(dict.fromkeys(body.ids))
    if not rids:
        raise BizError("请先选择要删除的申请")
    deleted = 0
    skipped: list[dict] = []
    for rid in rids:
        r = await db.get(Requisition, rid)
        if not r:
            continue
        if not reqsvc.can_manage(user, r):
            skipped.append({"id": r.id, "no": r.no, "reason": "无权删除该申请"})
            continue
        if await reqsvc.has_lines(db, r):
            skipped.append({"id": r.id, "no": r.no, "reason": "已生成领用行（已开单）"})
            continue
        if reqsvc.passed_first_node(r):
            skipped.append({"id": r.id, "no": r.no, "reason": "已通过审核节点，不能删除"})
            continue
        await reqsvc.delete(db, user, r)
        deleted += 1
    return {"deleted": deleted, "skipped": skipped}


@router.get("/requisitions/{rid}")
async def get_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await get_or_404(db, Requisition, rid, "申请")
    ids = await visible_user_ids(db, user)
    if ids is not None and r.user_id not in ids and r.created_by != user.id and await reqsvc.approver_capacity(db, user, r) is None:
        raise forbid()
    return await req_out(db, r, viewer=user, detail=True)


@router.put("/requisitions/{rid}")
async def update_req(rid: int, body: ReqIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.update(db, user, await get_or_404(db, Requisition, rid, "申请"), body.model_dump())
    return await req_out(db, r, viewer=user, detail=True)


@router.delete("/requisitions/{rid}")
async def delete_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await reqsvc.delete(db, user, await get_or_404(db, Requisition, rid, "申请"))
    return {"ok": True}


@router.post("/requisitions/{rid}/decide")
async def decide_req(rid: int, body: DecideIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.decide(db, user, await get_or_404(db, Requisition, rid, "申请"), body.approve, body.note)
    return await req_out(db, r, viewer=user)


@router.post("/requisitions/{rid}/cancel")
async def cancel_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await reqsvc.cancel(db, user, await get_or_404(db, Requisition, rid, "申请"))
    return {"ok": True}


@router.post("/requisitions/{rid}/issue-claim")
async def claim_issue_req(rid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await reqsvc.claim_issue(db, user, await get_or_404(db, Requisition, rid, "申请"))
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

"""领料申请与审核模块路由。"""
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...core import clock
from ...core.errors import BizError, forbid
from ...db.models import Delegate, LedgerLine, Project, Requisition, Todo, User
from ...platform.policies import admin_bypasses_sod, has_perm, is_admin, require_perm, visible_user_ids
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


def _delegating_principals(db: Session, user: User) -> list[int]:
    t = clock.now()
    return list(
        db.scalars(
            select(Delegate.principal_id).where(
                Delegate.agent_id == user.id, Delegate.start_at <= t, Delegate.end_at >= t
            )
        )
    )


@router.post("/requisitions")
def create_req(body: ReqIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = reqsvc.create(db, user, body.model_dump())
    return req_out(db, r, viewer=user)


@router.get("/requisitions")
def list_reqs(
    scope: str = "mine",
    status: str = "",
    q: str = "",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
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
            principals = [user.id] + _delegating_principals(db, user)
            stmt = stmt.where(
                Requisition.status == "PENDING",
                or_(Requisition.approver_id.in_(principals), Requisition.escalated_to_id == user.id),
                Requisition.user_id != user.id,
            )
    elif scope == "issue":
        require_perm(user, "issue:view")
        stmt = stmt.where(Requisition.status == "APPROVED")
    else:
        ids = visible_user_ids(db, user)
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
        recent = list(db.scalars(stmt.order_by(Requisition.id.desc()).limit(300)))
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
        extra = list(db.scalars(active_stmt.order_by(Requisition.id.desc())))
        rows = sorted([*recent, *extra], key=lambda r: r.id, reverse=True)
    else:
        rows = list(db.scalars(stmt.order_by(Requisition.id.desc()).limit(300)))
    return [req_out(db, r, viewer=user) for r in rows]


@router.post("/requisitions/batch-delete")
def batch_delete_reqs(body: BatchIdsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rids = list(dict.fromkeys(body.ids))
    if not rids:
        raise BizError("请先选择要删除的申请")
    deleted = 0
    skipped: list[dict] = []
    for rid in rids:
        r = db.get(Requisition, rid)
        if not r:
            continue
        if not reqsvc.can_manage(user, r):
            skipped.append({"id": r.id, "no": r.no, "reason": "无权删除该申请"})
            continue
        if reqsvc.has_lines(db, r):
            skipped.append({"id": r.id, "no": r.no, "reason": "已生成领用行（已开单）"})
            continue
        if r.issue_claimed_by and not is_admin(user):
            skipped.append({"id": r.id, "no": r.no, "reason": "领料专员已接单开单中"})
            continue
        reqsvc.delete(db, user, r)
        deleted += 1
    return {"deleted": deleted, "skipped": skipped}


@router.get("/requisitions/{rid}")
def get_req(rid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = get_or_404(db, Requisition, rid, "申请")
    ids = visible_user_ids(db, user)
    if ids is not None and r.user_id not in ids and r.created_by != user.id and reqsvc.approver_capacity(db, user, r) is None:
        raise forbid()
    return req_out(db, r, viewer=user, detail=True)


@router.put("/requisitions/{rid}")
def update_req(rid: int, body: ReqIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = reqsvc.update(db, user, get_or_404(db, Requisition, rid, "申请"), body.model_dump())
    return req_out(db, r, viewer=user, detail=True)


@router.delete("/requisitions/{rid}")
def delete_req(rid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    reqsvc.delete(db, user, get_or_404(db, Requisition, rid, "申请"))
    return {"ok": True}


@router.post("/requisitions/{rid}/decide")
def decide_req(rid: int, body: DecideIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = reqsvc.decide(db, user, get_or_404(db, Requisition, rid, "申请"), body.approve, body.note)
    return req_out(db, r, viewer=user)


@router.post("/requisitions/{rid}/cancel")
def cancel_req(rid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    reqsvc.cancel(db, user, get_or_404(db, Requisition, rid, "申请"))
    return {"ok": True}


@router.post("/requisitions/{rid}/issue-claim")
def claim_issue_req(rid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = reqsvc.claim_issue(db, user, get_or_404(db, Requisition, rid, "申请"))
    return req_out(db, r, viewer=user, detail=True)


@router.post("/requisitions/{rid}/issue-release")
def release_issue_req(rid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = reqsvc.release_issue(db, user, get_or_404(db, Requisition, rid, "申请"))
    return req_out(db, r, viewer=user, detail=True)


class ReturnReqIn(BaseModel):
    reason: str


@router.post("/requisitions/{rid}/return")
def return_req(rid: int, body: ReturnReqIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = reqsvc.return_to_applicant(db, user, get_or_404(db, Requisition, rid, "申请"), body.reason)
    return req_out(db, r, viewer=user, detail=True)

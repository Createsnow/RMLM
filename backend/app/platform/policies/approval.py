"""审批路由与代理策略（按岗路由 + 组织汇报链扩展位）。

现行口径：
1. 默认优先按组织汇报链路由到直属上级；无直属上级时按岗位顺序兜底（MANAGER → APPROVER → ADMIN）；
2. 静态授予 APPROVER（审核员）岗位的用户可协同审核非本人申请（按岗审批池）；
3. 代理审核人限同级或上级（系统管理员在非严格 SoD 模式下放开限制）。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core import clock
from ...core.errors import BizError
from ...db.models import Delegate, User
from .roles import admin_bypasses_sod, ancestors, descendants, is_admin, same_group


def default_approver(db: Session, applicant: User) -> User:
    if applicant.manager_id:
        mgr = db.get(User, applicant.manager_id)
        if mgr and mgr.active:
            return mgr
    subs = descendants(db, applicant.id)
    for role in ("MANAGER", "APPROVER", "ADMIN"):
        for u in db.scalars(select(User).where(User.active.is_(True), User.roles.like(f"%{role}%"))):
            if role in u.role_set and u.id != applicant.id and u.id not in subs:
                return u
    if admin_bypasses_sod(applicant):
        return applicant
    raise BizError("找不到审核人：请先为该账号设置直属上级，或配置审核员 / 管理员岗位")


def active_delegates(db: Session, principal_id: int) -> list[int]:
    t = clock.now()
    return list(
        db.scalars(
            select(Delegate.agent_id).where(
                Delegate.principal_id == principal_id,
                Delegate.start_at <= t,
                Delegate.end_at >= t,
            )
        )
    )


def validate_delegate(db: Session, principal: User, agent: User, *, operator: User | None = None) -> None:
    if principal.id == agent.id:
        raise BizError("代理人不能是本人")
    if is_admin(principal) or (operator is not None and is_admin(operator)):
        return
    if same_group(principal, agent):
        return
    if any(a.id == agent.id for a in ancestors(db, principal)):
        return
    raise BizError("代理审核人只能是同级或上级")

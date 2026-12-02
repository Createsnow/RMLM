"""审批路由与代理策略（分级审批扩展位）。

现行默认口径：直属上级审核，顶层自动路由至研发副总 / 管理员；代理限同级或上级。
后续按金额 / 物料分级 / 长周期扩展多级审批时，仅需在本文件扩展策略。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..errors import BizError
from ..models import Delegate, User
from .roles import ancestors, is_admin, same_group


def default_approver(db: Session, applicant: User) -> User:
    if applicant.manager_id:
        mgr = db.get(User, applicant.manager_id)
        if mgr and mgr.active:
            return mgr
    for role in ("VP", "ADMIN"):
        for u in db.scalars(select(User).where(User.active.is_(True), User.roles.like(f"%{role}%"))):
            if role in u.role_set and u.id != applicant.id:
                return u
    if is_admin(applicant):
        return applicant
    raise BizError("找不到审核人：请先为该账号设置直属上级")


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


def validate_delegate(db: Session, principal: User, agent: User) -> None:
    if principal.id == agent.id:
        raise BizError("代理人不能是本人")
    if is_admin(principal):
        return
    if same_group(principal, agent):
        return
    if any(a.id == agent.id for a in ancestors(db, principal)):
        return
    raise BizError("代理审核人只能是同级或上级")

"""审批路由与代理策略（按岗路由 + 组织汇报链扩展位）。

现行口径：
1. 默认优先按组织汇报链路由到直属上级；无直属上级时按岗位顺序兜底（MANAGER → APPROVER → ADMIN）；
2. 静态授予 APPROVER（审核员）岗位的用户可协同审核非本人申请（按岗审批池）；
3. 代理审核人限同级或上级（系统管理员在非严格 SoD 模式下放开限制）。
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import clock
from ...core.errors import BizError
from ...db.models import Delegate, User
from .roles import admin_bypasses_sod, ancestors, descendants, is_admin, same_group


async def default_approver(db: AsyncSession, applicant: User) -> User:
    if applicant.manager_id:
        mgr = await db.get(User, applicant.manager_id)
        if mgr and mgr.active:
            return mgr
    subs = await descendants(db, applicant.id)
    for role in ("MANAGER", "APPROVER", "ADMIN"):
        rows = (await db.scalars(select(User).where(User.active.is_(True), User.roles.like(f"%{role}%")))).all()
        for u in rows:
            if role in u.role_set and u.id != applicant.id and u.id not in subs:
                return u
    if admin_bypasses_sod(applicant):
        return applicant
    raise BizError("找不到审核人：请先为该账号设置直属上级，或配置审核员 / 管理员岗位")


async def active_delegates(db: AsyncSession, principal_id: int) -> list[int]:
    t = clock.now()
    return list(
        (
            await db.scalars(
                select(Delegate.agent_id).where(
                    Delegate.principal_id == principal_id,
                    Delegate.start_at <= t,
                    Delegate.end_at >= t,
                )
            )
        ).all()
    )


async def validate_delegate(db: AsyncSession, principal: User, agent: User, *, operator: User | None = None) -> None:
    if principal.id == agent.id:
        raise BizError("代理人不能是本人")
    if is_admin(principal) or (operator is not None and is_admin(operator)):
        return
    if same_group(principal, agent):
        return
    if any(a.id == agent.id for a in await ancestors(db, principal)):
        return
    raise BizError("代理审核人只能是同级或上级")

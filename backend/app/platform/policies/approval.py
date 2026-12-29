"""审批路由与代理策略（按岗路由 + 组织汇报链扩展位）。

现行口径：
1. 默认优先按组织汇报链路由到直属上级；无直属上级时按岗位顺序兜底（APPROVER → ADMIN）；
2. 静态授予 APPROVER（审核人）岗位（及 ADMIN）的用户始终可审核领料申请与延期（含本人提交，不受 RMLM_STRICT_SOD 限制）；
3. 代理审核人限同级或上级（系统管理员放开限制）。
"""
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ...core import clock
from ...core.errors import BizError
from ...db.models import Delegate, SysSetting, User
from .eligibility import eligible_ids
from .roles import ancestors, has_perm, is_admin, same_group


def override_key(d: Delegate) -> str:
    """只有管理员明确设立的委托可跨组。键包含双方，避免复用旧授权。"""
    return f"delegate_admin:{d.id}:{d.principal_id}:{d.agent_id}"


class ApprovalRoster:
    """只在当前操作中复用。列表、改派和决议采用同一份有效汇报链和代理关系。"""

    def __init__(self, users: dict[int, User], eligible: set[int], delegates: dict[int, list[int]]):
        self.users = users
        self.eligible = eligible
        self.delegates = delegates
        self.delegation_ids: set[int] = set()
        self.reviewers = [u.id for u in users.values() if u.id in eligible and has_perm(u, "req:approve")
                          and (not is_admin(u) or "APPROVER" in u.role_set)]
        self.admins = [u.id for u in users.values() if u.id in eligible and is_admin(u)]

    @classmethod
    async def load(cls, db: AsyncSession) -> "ApprovalRoster":
        eligible = await eligible_ids(db)
        rows = await db.scalars(select(User).options(load_only(User.id, User.roles, User.manager_id,
                                                                User.name, User.active, User.wecom_userid))
                                .order_by(User.id))
        users = {u.id: u for u in rows}
        now = clock.now()
        roster = cls(users, eligible, defaultdict(list))
        periods = list(await db.scalars(select(Delegate).where(
            Delegate.start_at <= now, Delegate.end_at > now,
        ).order_by(Delegate.id)))
        if not periods:
            return roster
        overrides = set(await db.scalars(select(SysSetting.key).where(
            SysSetting.key.in_([override_key(d) for d in periods]), SysSetting.value == "true",
        )))
        for d in periods:
            principal, agent = d.principal_id, d.agent_id
            if principal not in eligible or agent not in eligible or principal == agent:
                continue
            if not (override_key(d) in overrides or is_admin(users[principal])
                    or same_group(users[principal], users[agent]) or roster._reports_to(principal, agent)):
                continue
            roster.delegation_ids.add(d.id)
            if agent not in roster.delegates[principal]:
                roster.delegates[principal].append(agent)
        return roster

    def _reports_to(self, uid: int, parent: int) -> bool:
        seen = set()
        while uid in self.users and uid not in seen:
            seen.add(uid)
            uid = self.users[uid].manager_id
            if uid == parent:
                return True
        return False

    def primary(self, uid: int, *, exclude: int | None = None) -> int | None:
        if uid not in self.users:
            return None
        manager = self.users[uid].manager_id
        if manager in self.eligible and manager not in (uid, exclude):
            return manager
        for candidate in (*self.reviewers, *self.admins):
            if candidate not in (uid, exclude) and not self._reports_to(candidate, uid):
                return candidate
        # 仅有审核岗本人时仍允许提交。升级不可回派给原审核人。
        if exclude is None and uid in self.eligible and has_perm(self.users[uid], "req:approve"):
            return uid
        return None


async def default_approver(db: AsyncSession, applicant: User) -> User:
    roster = await ApprovalRoster.load(db)
    uid = roster.primary(applicant.id)
    if uid is not None:
        return await db.get(User, uid)
    raise BizError("找不到审核人：请先为该账号设置直属上级，或配置审核人 / 系统管理员岗位")


async def active_delegates(db: AsyncSession, principal_id: int) -> list[int]:
    return (await ApprovalRoster.load(db)).delegates.get(principal_id, [])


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

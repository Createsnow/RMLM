"""按汇报关系和委托分派审核。具备审核权限的使用人也可直接审核本人申请。"""
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ...core import clock
from ...core.errors import BizError
from ...db.models import Delegate, SysSetting, Todo, User
from .eligibility import eligible_ids
from .roles import ancestors, has_perm, is_admin, same_group

_REMINDER_PREFIX = "领料申请 "
_REMINDER_SUFFIX = " 已超过 4 小时未审核，请尽快处理"


def approval_reminder_title(no: str) -> str:
    return f"{_REMINDER_PREFIX}{no}{_REMINDER_SUFFIX}"


def is_approval_reminder(t: Todo) -> bool:
    """仅匹配原催办模板，避免把含有类似字样的退单等通知视为催办。"""
    title = t.title or ""
    return (t.is_notice and t.kind == "NOTICE" and t.ref_type == "req"
            and title.startswith(_REMINDER_PREFIX) and title.endswith(_REMINDER_SUFFIX))


def override_key(d: Delegate) -> str:
    """只有管理员明确设立的委托可跨组。键包含双方，避免复用旧授权。"""
    return f"delegate_admin:{d.id}:{d.principal_id}:{d.agent_id}"


@dataclass(frozen=True)
class ApprovalPlan:
    primary: int | None
    delegates: tuple[int, ...] = ()
    escalated_to: int | None = None
    self_reviewer: int | None = None

    @property
    def targets(self) -> dict[int, bool]:
        """一级待办收件人，值表示是否以代理身份办理。"""
        if self.primary is None:
            return {}
        return {self.primary: False, **dict.fromkeys(self.delegates, True)}

    def require_primary(self) -> int:
        if self.primary is None:
            raise BizError("找不到审核人，请配置在岗直属上级、审核人或系统管理员")
        return self.primary

    def capacity(self, user: User) -> str | None:
        """沿用 SELF 表示主审，SELF_REVIEW 单独标记本人自审。"""
        if user.clearance_only or not user.active:
            return None
        if user.id == self.self_reviewer:
            return "SELF_REVIEW"
        if user.id == self.primary:
            return "SELF"
        if user.id in self.delegates:
            return "DELEGATE"
        if user.id == self.escalated_to:
            return "ESCALATED"
        return None


class ApprovalRoster:
    """只在当前操作中复用。列表、改派和决议采用同一份有效汇报链和代理关系。"""

    def __init__(self, users: dict[int, User], eligible: set[int], delegates: dict[int, list[int]]):
        self.users = users
        self.eligible = eligible
        self.delegates = delegates
        self.delegation_ids: set[int] = set()
        reviewers = [u.id for u in users.values() if u.id in eligible and has_perm(u, "req:approve")
                     and (not is_admin(u) or "APPROVER" in u.role_set)]
        self.admins = [u.id for u in users.values() if u.id in eligible and is_admin(u)]
        self._fallback_ids = tuple(dict.fromkeys(reviewers + self.admins))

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

    def _primary(self, uid: int, excluded: set[int]) -> int | None:
        if uid not in self.users:
            return None
        # 主管本人代提交时，沿汇报链跳过涉单人员。无有效上级仍按既有岗位顺序单人兜底。
        manager = self.users[uid].manager_id
        seen = {uid}
        while manager in self.eligible and manager in excluded and manager not in seen:
            seen.add(manager)
            manager = self.users[manager].manager_id
        if manager in self.eligible and manager not in excluded:
            return manager
        for candidate in self._fallback_ids:
            if candidate not in excluded and not self._reports_to(candidate, uid):
                return candidate
        return None

    def plan(self, uid: int, *, submitter: int | None = None, resubmitter: int | None = None,
             escalated: bool = False) -> ApprovalPlan:
        """自审只授予有审核权限的当前使用人，不随委托、代提或重提转移。"""
        excluded = {i for i in (uid, submitter, resubmitter) if i is not None}
        owner = self.users.get(uid)
        self_reviewer = uid if owner and uid in self.eligible and has_perm(owner, "req:approve") else None
        primary = self._primary(uid, excluded)
        if primary is None:
            # 找不到其他主审时仍需手动审核，且不能把自审资格委托给他人。
            return ApprovalPlan(self_reviewer, self_reviewer=self_reviewer)
        agents = tuple(i for i in self.delegates.get(primary, ()) if i not in excluded)
        up = self._primary(primary, excluded | {primary}) if escalated else None
        return ApprovalPlan(primary, agents, up, self_reviewer)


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

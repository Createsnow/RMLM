"""待办首次分派与换岗。保留原始任务与时限，仅补缺口并结束失去资格的任务及其升级。"""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from ....db.models import Event, LedgerLine, Todo, User
from ....platform.common import add_todos_bulk, close_todo_ids, users_with_role
from ....platform.hooks import manager_change_user_ids
from ....platform.policies import has_perm, roles_with_perm
from ....platform.policies.approval import ApprovalPlan, ApprovalRoster


async def duty_users(db: AsyncSession, role: str, permission: str) -> list[User]:
    """常规业务只派给仍有办理权限的当岗人员，空岗时才请系统管理员接管。"""
    staff = [u for u in await users_with_role(db, role) if has_perm(u, permission)]
    return staff or [u for u in await users_with_role(db, "ADMIN") if has_perm(u, permission)]


class Assignments:
    """批量核对。只核对显式列入计划的事项，不碰其他业务的历史任务。"""

    def __init__(self, rows):
        self.groups = defaultdict(list)
        self.remove = []
        self.create = []
        for row in rows:
            self.groups[row.kind, row.ref_type, row.ref_id].append(row)

    @classmethod
    async def load(cls, db: AsyncSession, kinds, *where):
        return cls(await db.scalars(select(Todo).where(
            Todo.kind.in_(kinds), Todo.level == 1, Todo.is_notice.is_(False), Todo.state == "OPEN",
            *where,
        ).order_by(Todo.id)))

    def sync(self, key, users, *, title=None, due=None, created=None, proxies=()):
        kind, ref_type, ref_id = key
        existing = self.groups.get(key, [])
        missing = set(users)
        for t in existing:
            if t.user_id in missing:
                missing.remove(t.user_id)
                if kind == "LINE_APPROVE" and t.title.endswith("【代理】") != (t.user_id in proxies):
                    # 同一人可能从代理转为主审，保留原待办和时限，仅更新代理标记。
                    t.title = t.title.removesuffix("【代理】") + ("【代理】" if t.user_id in proxies else "")
            else:
                self.remove.append(t)
        if existing:
            title = title or existing[0].title
            due = existing[0].due_at or due
            created = existing[0].created_at
        for uid in sorted(missing):
            self.create.append(dict(
                kind=kind, ref_type=ref_type, ref_id=ref_id, user_id=uid,
                title=(title + ("【代理】" if uid in proxies else ""))[:255],
                due_at=due, created_at=created,
            ))

    def review(self, kind: str, event: Event, users, title: str, *, proxies=()):
        self.sync((kind, "event", event.id), users, title=title, proxies=proxies,
                  due=event.created_at + timedelta(hours=24), created=event.created_at)

    async def apply(self, db: AsyncSession):
        if self.remove:
            await close_todo_ids(db, [row.id for row in self.remove])
        if self.create:
            await add_todos_bulk(db, self.create)


HOLDER_KINDS = ("QCONFIRM", "OVERDUE", "PROJECT_CLOSED", "RENEW_REMIND", "LAB_CONCLUSION")


async def sync_holders(db: AsyncSession, line: LedgerLine | None = None):
    where = [Todo.ref_type == "line"]
    if line is not None:
        where.append(Todo.ref_id == line.id)
    tasks = await Assignments.load(db, HOLDER_KINDS, *where)
    if not tasks.groups:
        return
    if line is not None:
        holders = {line.id: line.holder_id}
    else:
        ids = {key[2] for key in tasks.groups}
        holders = dict((await db.execute(select(LedgerLine.id, LedgerLine.holder_id).where(
            LedgerLine.id.in_(ids), LedgerLine.voided.is_(False),
        ))).all())
    for key in tasks.groups:
        if key[2] in holders:
            tasks.sync(key, {holders[key[2]]})
    await tasks.apply(db)


def line_plan(roster: ApprovalRoster, line: LedgerLine, ev: Event) -> ApprovalPlan:
    """转交后按当前持有人派审，原提交人仍须回避。延期不增加领料的升级审核人。"""
    return roster.plan(line.holder_id, submitter=ev.operator_id)


def pending_line_requests():
    return select(Event, LedgerLine).join(LedgerLine, LedgerLine.id == Event.line_id).where(
        Event.etype.in_(("RENEW", "DUE_CHANGE")), Event.status == "PENDING",
    ).options(lazyload(LedgerLine.events))


async def sync_line_requests(db: AsyncSession, *, line: LedgerLine | None = None,
                             new_event: Event | None = None, why: str = ""):
    """首次提交需要有效主审。换岗时允许暂时无人接收，后续可重新分派。"""
    if new_event is not None:
        assert line is not None and new_event.line_id == line.id
        pending = [(new_event, line)]
        tasks = Assignments([])
    else:
        query = pending_line_requests()
        if line is not None:
            query = query.where(Event.line_id == line.id)
        pending = (await db.execute(query)).all()
        if not pending:
            return
        tasks = await Assignments.load(db, ["LINE_APPROVE"], Todo.ref_type == "event",
                                       Todo.ref_id.in_([e.id for e, _ in pending]))
    roster = await ApprovalRoster.load(db)
    changed = manager_change_user_ids(db)
    for event, current in pending:
        plan = line_plan(roster, current, event)
        if new_event is not None:
            plan.require_primary()
        title = (f"续期审核：{current.code} 续 {event.extra['months']} 个月" if event.etype == "RENEW"
                 else f"改归还日审核：{current.code} → {event.extra['new_date']}")
        reason = why or ("（直属上级变更后改派）" if current.holder_id in changed else "")
        tasks.review("LINE_APPROVE", event, plan.targets, title + reason, proxies=plan.delegates)
    await tasks.apply(db)
    await db.flush()


async def sync_reversal_reviews(db: AsyncSession, *, new_event: Event | None = None) -> None:
    """所有在岗复核人均可收到待办，发起人兼任多个复核岗位也只收一次。"""
    if new_event is not None:
        pending = [new_event]
        tasks = Assignments([])
    else:
        pending = (await db.scalars(select(Event).where(
            Event.etype == "REVERSAL", Event.status == "PENDING"))).all()
        if not pending:
            return
        tasks = await Assignments.load(db, ["REVERSAL_REVIEW"], Todo.ref_type == "event",
                                       Todo.ref_id.in_([rev.id for rev in pending]))
    reviewers = set()
    for role in roles_with_perm("recon:close"):
        reviewers.update(u.id for u in await users_with_role(db, role))
    for rev in pending:
        tasks.review("REVERSAL_REVIEW", rev, reviewers, f"冲销复核：{rev.code} 事件 #{rev.reverses_id}")
    await tasks.apply(db)

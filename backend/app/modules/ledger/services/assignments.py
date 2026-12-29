"""未办事项换岗。保留原始任务与时限，仅补缺口并结束失去资格的任务及其升级。"""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....db.models import Event, LedgerLine, Todo, User
from ....platform.common import add_todos_bulk, close_todo_ids, users_with_role
from ....platform.policies import has_perm
from ....platform.policies.approval import ApprovalRoster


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

    async def apply(self, db: AsyncSession):
        if self.remove:
            await close_todo_ids(db, [row.id for row in self.remove])
        if self.create:
            await add_todos_bulk(db, self.create)


HOLDER_KINDS = ("QCONFIRM", "OVERDUE", "MUST_RETURN", "PROJECT_CLOSED", "RENEW_REMIND", "LAB_CONCLUSION")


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


def line_targets(roster: ApprovalRoster, line: LedgerLine, ev: Event):
    primary = roster.primary(line.holder_id)
    involved = {ev.operator_id, line.holder_id}
    # 普通上级代录的延期不能由其本人决议，保留具备审核权限者的既有自审口径。
    direct = set(roster.reviewers)
    if primary is not None:
        if primary not in involved or has_perm(roster.users[primary], "req:approve"):
            direct.add(primary)
    direct.update(uid for uid in involved if uid in roster.eligible and has_perm(roster.users[uid], "req:approve"))
    proxies = set(roster.delegates.get(primary, ())) - involved - direct
    return (direct | proxies) or set(roster.admins), proxies


async def sync_line_requests(db: AsyncSession, *, line: LedgerLine | None = None, why: str = ""):
    query = select(Event, LedgerLine).join(LedgerLine, LedgerLine.id == Event.line_id).where(
        Event.etype.in_(("RENEW", "DUE_CHANGE")), Event.status == "PENDING",
    )
    if line is not None:
        query = query.where(Event.line_id == line.id)
    pending = (await db.execute(query)).all()
    if not pending:
        return
    roster = await ApprovalRoster.load(db)
    tasks = await Assignments.load(db, ["LINE_APPROVE"], Todo.ref_type == "event",
                                   Todo.ref_id.in_([e.id for e, _ in pending]))
    for event, current in pending:
        targets, proxies = line_targets(roster, current, event)
        title = (f"续期审核：{current.code} 续 {event.extra['months']} 个月" if event.etype == "RENEW"
                 else f"改归还日审核：{current.code} → {event.extra['new_date']}")
        tasks.sync(("LINE_APPROVE", "event", event.id), targets, title=title + why,
                   due=event.created_at + timedelta(hours=24), created=event.created_at, proxies=proxies)
    await tasks.apply(db)

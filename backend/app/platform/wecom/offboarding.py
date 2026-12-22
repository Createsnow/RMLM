"""企微离职核对：先确定本批人员状态，再分派清零待办。"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...db.models import Todo, User
from ..common import add_todo, close_todo, kv_get, kv_set
from ..hooks import check_offboard_blockers, format_offboard_blockers
from .constants import ACTIVE_STATUSES, STATUS_DISABLED, STATUS_QUIT

PENDING_KEY = "wecom_offboard_pending"


def _admin_guard(admins: list[User]) -> dict:
    local = sum(not u.wecom_userid for u in admins)
    return {
        "active_count": len(admins),
        "local_count": local,
        "needs_handover": not local and len(admins) <= 1,
    }


def _open_tasks():
    return select(Todo).where(Todo.kind == "OFFBOARD", Todo.ref_type == "user", Todo.state == "OPEN")


async def _previous(db: AsyncSession) -> tuple[dict[int, str], bool]:
    # 绑定变化后，旧企微身份的离职标记不能套到新身份。首次升级兼容原有待办。
    raw = await kv_get(db, PENDING_KEY)
    if raw is not None:
        return {int(k): v for k, v in raw.items()}, False
    ids = _open_tasks().with_only_columns(Todo.ref_id)
    rows = await db.execute(select(User.id, User.wecom_userid).where(
        User.id.in_(ids), User.active.is_(True), User.wecom_userid.is_not(None),
    ))
    return dict(rows.all()), True


async def offboarding_status(db: AsyncSession) -> dict:
    """仅报告当前管理交接风险。清零中的离职管理员不算可交接人选。"""
    previous, _ = await _previous(db)
    candidates = await db.scalars(select(User).where(
        User.active.is_(True), User.id.in_(previous.keys()) | User.roles.like("%ADMIN%"),
    ))
    pending, admins = [], []
    for u in candidates:
        if u.id in previous and previous[u.id] == u.wecom_userid:
            pending.append(u.id)
        elif "ADMIN" in u.role_set:
            admins.append(u)
    return {"admin_guard": _admin_guard(admins), "offboard_pending_ids": sorted(pending)}


async def _reconcile_tasks(
    db: AsyncSession, user_id: int, old: list[Todo], recipients: list[User], title: str, eligible: dict[int, User],
) -> None:
    """保留仍有效的一级待办及其升级记录，只为变化的收件人重新派发。"""
    wanted = {u.id for u in recipients}
    kept = {}
    for t in old:
        if t.level == 1 and t.user_id in wanted:
            kept.setdefault(t.user_id, t)
    kept_ids = {t.id for t in kept.values()}
    for t in old:
        if t.id in kept_ids:
            t.title = title
            continue
        if t.level > 1 and t.parent_id in kept_ids and t.user_id in eligible:
            continue
        if t.push_state in ("PENDING", "WAIT"):
            t.push_state = None
        await close_todo(db, t)
    for u in recipients:
        if u.id not in kept:
            await add_todo(db, u.id, "OFFBOARD", title, "user", user_id)


async def apply_offboarding(
    db: AsyncSession,
    users: list[User],
    targets: list[User],
    infos: dict[str, dict],
    deleted_uids: set[str],
) -> dict:
    """只采信明确的删除、停用、离职或在职状态。未读取到的人员保留上次判断。"""
    previous, first_sync = await _previous(db)
    pending = {u.id: u.wecom_userid for u in users
               if u.active and u.wecom_userid and previous.get(u.id) == u.wecom_userid}
    # 局部同步可能补查到范围外的上级。明确离职的不能接收待办，只处理本次目标的账号状态。
    gone = {}
    for uid, info in infos.items():
        status = int(info.get("status") or 0)
        if status in (STATUS_DISABLED, STATUS_QUIT):
            gone[uid] = "企微已停用" if status == STATUS_DISABLED else "企微已离职"
    gone.update(dict.fromkeys(deleted_uids, "企微已删除"))
    changed = []
    for u in targets:
        uid = u.wecom_userid
        if uid in gone:
            reason = gone[uid]
            blockers = await check_offboard_blockers(db, u.id)
            if any(blockers.values()):
                pending[u.id] = uid
                changed.append((u, "blocked", f"{reason}，{format_offboard_blockers(blockers)}"))
            else:
                pending.pop(u.id, None)
                u.active = False
                changed.append((u, "deactivated", f"{reason}，无未清事项"))
        elif u.id in pending and int(infos.get(uid, {}).get("status") or 0) in ACTIVE_STATUSES:
            pending.pop(u.id)
            changed.append((u, "recovered", "企微已恢复在职，撤销离职清零待办"))

    eligible = {u.id: u for u in users if u.active and u.id not in pending and u.wecom_userid not in gone}
    admins = sorted((u for u in eligible.values() if "ADMIN" in u.role_set), key=lambda u: u.id)
    stats = {
        "deactivated": 0, "blocked": 0, "recovered": 0, "unrouted": 0,
        "admin_guard": _admin_guard(admins), "offboard_details": [],
    }
    # 即使无人可接收待办，也保留离职标记，避免下次局部同步把此人当作可用上级。
    if first_sync or pending != previous:
        await kv_set(db, PENDING_KEY, pending)
    old = defaultdict(list)
    if changed or previous.keys() - pending.keys():
        for t in await db.scalars(_open_tasks().order_by(Todo.id)):
            old[t.ref_id].append(t)
    for u, state, reason in changed:
        stats[state] += 1
        role, recipients = None, []
        if state == "blocked":
            manager = eligible.get(u.manager_id)
            if manager:
                role, recipients = "manager", [manager]
            elif admins:
                role, recipients = "admin", admins
            else:
                stats["unrouted"] += 1
        await _reconcile_tasks(db, u.id, old.pop(u.id, []), recipients, f"{u.name} {reason}"[:250], eligible)
        stats["offboard_details"].append({
            "user_id": u.id, "username": u.username, "name": u.name, "state": state, "reason": reason,
            "recipient_role": role, "recipients": [f"{a.name}（{a.username}）" for a in recipients],
        })
    for uid in previous.keys() - pending.keys():
        if uid in old:
            await _reconcile_tasks(db, uid, old[uid], [], "", eligible)
    await db.flush()
    return stats

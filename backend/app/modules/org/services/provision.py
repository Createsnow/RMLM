"""企业微信通讯录点选开通账号服务（归属 org 模块，统一维护 users 表写入边界）。"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
import inspect

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core.errors import BizError
from ....core.security import default_initial_password, hash_password_async
from ....db.models import User, WeComMember
from ....platform.policies import ROLES, descendants
from ....platform.wecom.availability import is_stale, stale_scope
from ....platform.wecom.constants import ACTIVE_STATUSES
from ....platform.wecom.directory import link_subordinates, suggest_username
from ....platform.wecom.offboarding import offboarding_status

UserFormatter = Callable[[User, AsyncSession], Awaitable[dict] | dict]

SKIP_REASONS = {
    "missing": "未找到该成员，请重新同步通讯录",
    "out_of_scope": "已移出同步范围",
    "inactive": "企微已停用或离职",
    "stale": "目录读取不完整，请重新同步后再试",
    "bound": "已绑定系统账号",
    "duplicate": "本次选择中重复",
}


def _member_issue(member: WeComMember | None, scope: dict) -> str | None:
    if member is None:
        return "missing"
    if not member.in_scope:
        return "out_of_scope"
    if member.status not in ACTIVE_STATUSES:
        return "inactive"
    if is_stale(scope, member):
        return "stale"
    return None


async def validate_directory_pick(
    db: AsyncSession, user: User, selected: str, userid: str | None, emp_no: str | None,
    manager_id: int | None = None,
) -> None:
    """只校验从目录点选的成员。手工录入和既有绑定的普通编辑不依赖目录。"""
    if not userid or selected != userid:
        raise BizError("所选企微成员与提交的企微账号不一致，请重新选择", 409)
    member = await db.get(WeComMember, userid, with_for_update=True, populate_existing=True)
    if not member or member.userid != userid:
        raise BizError(SKIP_REASONS["missing"], 409)
    issue = _member_issue(member, await stale_scope(db, current=True))
    if issue:
        raise BizError(SKIP_REASONS[issue], 409)
    if user.id:
        await db.refresh(user, with_for_update=True)
        if user.wecom_userid:
            raise BizError("系统账号已绑定企微成员，请刷新后重新核对", 409)
    remote_no = (member.emp_no or "").strip()
    if remote_no and any((no or "").strip() not in ("", remote_no) for no in (user.emp_no, emp_no)):
        raise BizError("工号不一致，请先核实并更正资料", 409)
    if manager_id and manager_id != user.manager_id:
        pending = (await offboarding_status(db))["offboard_pending_ids"]
        await _validate_manager(db, manager_id, pending)


async def _validate_manager(db: AsyncSession, manager_id: int, pending) -> None:
    manager = await db.get(User, manager_id, with_for_update={"read": True}, populate_existing=True)
    if not manager or not manager.active or manager_id in pending:
        raise BizError("直属上级已不可用，请重新选择", 409)


def _default_user_dict(u: User, _db: AsyncSession) -> dict:
    return {
        "id": u.id, "username": u.username, "name": u.name, "emp_no": u.emp_no,
        "title": u.title, "manager_id": u.manager_id, "roles": sorted(u.role_set),
        "active": u.active, "wecom_userid": u.wecom_userid,
    }


async def provision_members(
    db: AsyncSession,
    userids: list[str],
    roles: list[str] | None = None,
    password: str | None = None,
    username: str | None = None,
    emp_no: str | None = None,
    title: str | None = None,
    manager_id: int | None = None,
    format_user: UserFormatter | None = None,
) -> dict:
    """从已缓存的企微通讯录中单人或批量开通系统账号，自动带入工号/岗位/UserID 并关联直属上级。"""
    uids = [x.strip() for x in userids if x and x.strip()]
    if not uids:
        raise BizError("请先选择要开通的企微成员")
    role_list = list(roles or ["USER"])
    bad = [r for r in role_list if r not in ROLES]
    if bad:
        raise BizError(f"角色不存在：{bad}")
    role_str = ",".join(sorted(set(role_list) | {"USER"}))
    single = len(uids) == 1

    # 按数据库的唯一索引排序规则核对绑定，避免 MySQL 下大小写差异绕过 Python 的字符串比较。
    rows = (await db.execute(
        select(WeComMember, User.id)
        .outerjoin(User, User.wecom_userid == WeComMember.userid)
        .where(WeComMember.userid.in_(uids))
        .with_for_update()
    )).all()
    members = {m.userid: m for m, _ in rows}
    bound = {m.userid for m, account_id in rows if account_id is not None}
    scope = await stale_scope(db, current=True)
    pending = set((await offboarding_status(db))["offboard_pending_ids"])

    existing_users = list((await db.scalars(select(User))).all())
    by_wx = {u.wecom_userid: u for u in existing_users if u.wecom_userid}
    taken_usernames = {u.username for u in existing_users}

    if single and manager_id is not None:
        await _validate_manager(db, manager_id, pending)

    custom_pw = (password or "").strip()
    custom_pw_hash = await hash_password_async(custom_pw) if custom_pw else None

    created_pairs: list[tuple[User, WeComMember]] = []
    created_pws: list[str] = []
    skipped_details = []
    seen: set[str] = set()
    for uid in uids:
        m = members.get(uid)
        issue = _member_issue(m, scope)
        if uid in seen:
            issue = "duplicate"
        elif uid in bound:
            issue = "bound"
        seen.add(uid)
        if issue:
            reason = SKIP_REASONS[issue]
            if single:
                raise BizError(f"{m.name if m else uid}：{reason}")
            skipped_details.append({"userid": uid, "name": m.name if m else None, "code": issue, "reason": reason})
            continue

        use_emp_no = (emp_no.strip() if single and emp_no is not None else (m.emp_no or "")).strip() or None
        use_title = (title.strip() if single and title is not None else (m.position or "")).strip() or None
        if single and username and username.strip():
            use_username = username.strip()
            if use_username in taken_usernames:
                raise BizError("账号已存在")
        else:
            use_username = suggest_username(use_emp_no, m.userid, taken_usernames)
        taken_usernames.add(use_username)

        user_raw_pw = custom_pw or default_initial_password(use_emp_no, fallback=use_username)
        user_pw_hash = custom_pw_hash or await hash_password_async(user_raw_pw)

        u = User(
            username=use_username,
            name=m.name,
            emp_no=use_emp_no,
            title=use_title,
            roles=role_str,
            password_hash=user_pw_hash,
            wecom_userid=m.userid,
            active=True,
        )
        db.add(u)
        by_wx[m.userid] = u
        created_pairs.append((u, m))
        created_pws.append(user_raw_pw)

    await db.flush()

    for u, m in created_pairs:
        if single and manager_id is not None:
            if manager_id == u.id or manager_id in await descendants(db, u.id):
                raise BizError("直属上级不能是本人或其下属")
            u.manager_id = manager_id
            await db.flush()
            continue
        if m.direct_leader:
            leader = by_wx.get(m.direct_leader)
            if (leader and leader.active and leader.id not in pending
                    and leader.id != u.id and leader.id not in await descendants(db, u.id)):
                u.manager_id = leader.id
                await db.flush()

    linked_total = 0
    for u, _ in created_pairs:
        linked_total += await link_subordinates(db, u)

    fmt = format_user or _default_user_dict
    pw_label = None
    if created_pairs:
        pw_label = custom_pw or (created_pws[0] if len(created_pws) == 1 else "adt#+工号")
    formatted = []
    for u, _ in created_pairs:
        res = fmt(u, db)
        formatted.append(await res if inspect.isawaitable(res) else res)
    return {
        "created": len(created_pairs),
        "skipped": len(skipped_details),
        "skipped_details": skipped_details,
        "linked_subordinates": linked_total,
        "initial_password": pw_label,
        "users": formatted,
    }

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
from ....platform.wecom.constants import ACTIVE_STATUSES
from ....platform.wecom.directory import link_subordinates, suggest_username

UserFormatter = Callable[[User, AsyncSession], Awaitable[dict] | dict]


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
    uids = list(dict.fromkeys(x.strip() for x in userids if x and x.strip()))
    if not uids:
        raise BizError("请先选择要开通的企微成员")
    role_list = list(roles or ["USER"])
    bad = [r for r in role_list if r not in ROLES]
    if bad:
        raise BizError(f"角色不存在：{bad}")
    role_str = ",".join(sorted(set(role_list) | {"USER"}))
    single = len(uids) == 1

    members = {m.userid: m for m in (await db.scalars(select(WeComMember).where(WeComMember.userid.in_(uids)))).all()}
    if single and uids[0] not in members:
        raise BizError("企微通讯录中未找到该成员，请先同步企微通讯录")

    existing_users = list((await db.scalars(select(User))).all())
    by_wx = {u.wecom_userid: u for u in existing_users if u.wecom_userid}
    taken_usernames = {u.username for u in existing_users}

    if single and manager_id is not None:
        mgr = await db.get(User, manager_id)
        if not mgr:
            raise BizError("直属上级不存在")

    custom_pw = (password or "").strip()
    custom_pw_hash = await hash_password_async(custom_pw) if custom_pw else None

    created_pairs: list[tuple[User, WeComMember]] = []
    created_pws: list[str] = []
    skipped = 0
    for uid in uids:
        m = members.get(uid)
        if m is None:
            skipped += 1
            continue
        if uid in by_wx:
            if single:
                raise BizError(f"{m.name} 已开通系统账号（{by_wx[uid].username}）")
            skipped += 1
            continue
        if m.status not in ACTIVE_STATUSES:
            if single:
                raise BizError(f"{m.name} 已在企业微信停用或离职，无法开通")
            skipped += 1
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

    if not created_pairs:
        raise BizError("所选人员均已开通或不可开通")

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
            if leader and leader.active and leader.id != u.id and leader.id not in await descendants(db, u.id):
                u.manager_id = leader.id
                await db.flush()

    linked_total = 0
    for u, _ in created_pairs:
        linked_total += await link_subordinates(db, u)

    fmt = format_user or _default_user_dict
    pw_label = custom_pw or (created_pws[0] if len(created_pws) == 1 else "adt#+工号")
    formatted = []
    for u, _ in created_pairs:
        res = fmt(u, db)
        formatted.append(await res if inspect.isawaitable(res) else res)
    return {
        "created": len(created_pairs),
        "skipped": skipped,
        "linked_subordinates": linked_total,
        "initial_password": pw_label,
        "users": formatted,
    }

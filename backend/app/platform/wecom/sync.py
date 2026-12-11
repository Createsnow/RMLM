"""企业微信通讯录同步编排（部门树 / 节点增量 / 已开通账号核对 / 离职处理）。"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import clock
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import User, WeComMember
from ..common import add_todo, close_todos, save_job, users_with_role
from ..hooks import check_offboard_blockers, emit_manager_changed, format_offboard_blockers
from ..policies.roles import descendants
from .cache import (
    collect_depts,
    collect_members,
    expand_tags,
    extract_emp_no,
    save_depts_cache,
    save_members_cache,
)
from .client import WeComClient, fetch_user, make_client
from .constants import (
    ACTIVE_STATUSES,
    JOB,
    LARGE_SCOPE_DEPT_LIMIT,
    STATUS_ACTIVE,
    STATUS_DISABLED,
    STATUS_QUIT,
)
from .scope import sync_scope

log = logging.getLogger("rmlm.wecom")
_sync_busy = False


async def sync_depts(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """仅同步企微可见范围内的部门树（不拉取成员，秒级完成），供管理员在网页选择需要同步的节点。"""
    global _sync_busy
    if _sync_busy:
        raise BizError("企业微信通讯录正在同步中，请稍候再试", 409)
    _sync_busy = True
    own = client is None
    try:
        client = client or client_factory()
        if settings.wecom_sync_depts or settings.wecom_sync_tags:
            scope_users, scope_depts, scope_tags = [], list(settings.wecom_sync_depts), list(settings.wecom_sync_tags)
        else:
            scope_users, scope_depts, scope_tags = await client.agent_scope()
        scope_users, scope_depts = await expand_tags(client, scope_users, scope_depts, scope_tags)
        if not scope_depts and not scope_users:
            return {"depts": 0, "scope_empty": True}
        dept_map = await collect_depts(client, scope_depts, include_children=True)
        for uid in scope_users:
            flag, info = await fetch_user(client, uid)
            if flag != "OK" or info is None:
                continue
            for d in info.get("department") or []:
                if str(d).isdigit() and int(d) not in dept_map:
                    detail = await client.get_department(int(d))
                    if detail:
                        dept_map[detail["id"]] = detail
        if dept_map:
            await save_depts_cache(db, dept_map, replace_depts=True, mark_members_synced=None)
        return {"depts": len(dept_map), "scope_empty": False}
    finally:
        if own and client is not None:
            await client.close()
        _sync_busy = False


def _bind_unbound_from_infos(users: list[User], dir_infos: dict[str, dict], used_wx: set[str]) -> int:
    """按唯一姓名自动绑定系统里已开通但尚未填企微 UserID 的账号；绝不自动新建账号。"""
    if not dir_infos:
        return 0
    name_count: dict[str, int] = {}
    for u in users:
        if u.active and not u.wecom_userid:
            name_count[u.name] = name_count.get(u.name, 0) + 1
    by_name = {u.name: u for u in users if u.active and not u.wecom_userid and name_count[u.name] == 1}
    if not by_name:
        return 0

    candidates: list[tuple[str, dict, str]] = []
    wx_name_count: dict[str, int] = {}
    for uid, info in dir_infos.items():
        if uid in used_wx:
            continue
        if int(info.get("status") or STATUS_ACTIVE) not in ACTIVE_STATUSES:
            continue
        name = (info.get("name") or "").strip()
        if name:
            wx_name_count[name] = wx_name_count.get(name, 0) + 1
            candidates.append((uid, info, name))

    bound = 0
    for uid, info, name in candidates:
        if wx_name_count.get(name) != 1 or name not in by_name:
            continue
        u = by_name.pop(name)
        u.wecom_userid = uid
        used_wx.add(uid)
        bound += 1
    return bound


def _is_gone(uid: str, info: dict | None, deleted_uids: set[str]) -> bool:
    if uid in deleted_uids:
        return True
    return info is not None and int(info.get("status") or STATUS_ACTIVE) in (STATUS_DISABLED, STATUS_QUIT)


async def sync_contacts(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    dept_ids: list[int] | None = None,
    include_children: bool | None = None,
    only_bound_users: bool = False,
    force: bool = False,
    is_daily: bool = False,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """同步企微通讯录目录缓存 + 核对已开通账号（绝不自动新建系统账号）。"""
    global _sync_busy
    if _sync_busy:
        raise BizError("企业微信通讯录正在同步中，请稍候再试", 409)
    _sync_busy = True
    try:
        return await _sync_contacts_locked(
            db,
            client,
            dept_ids=dept_ids,
            include_children=include_children,
            only_bound_users=only_bound_users,
            force=force,
            is_daily=is_daily,
            client_factory=client_factory,
        )
    finally:
        _sync_busy = False


async def _sync_contacts_locked(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    dept_ids: list[int] | None = None,
    include_children: bool | None = None,
    only_bound_users: bool = False,
    force: bool = False,
    is_daily: bool = False,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    own = client is None
    client = client or client_factory()
    stats: dict = {
        "mode": "full",
        "depts": 0,
        "members": 0,
        "scope_empty": False,
        "needs_scope_selection": False,
        "synced_depts": [],
        "checked": 0,
        "bound": 0,
        "updated": 0,
        "manager_set": 0,
        "deactivated": 0,
        "blocked": 0,
        "skipped": 0,
        "out_of_scope": [],
    }
    users = list((await db.scalars(select(User))).all())
    used_wx = {u.wecom_userid for u in users if u.wecom_userid}
    infos: dict[str, dict] = {}
    deleted_uids: set[str] = set()
    no_priv: list[User] = []

    try:
        dir_infos: dict[str, dict] = {}
        if only_bound_users:
            stats["mode"] = "bound_only"
        elif dept_ids:
            clean_ids = list(dict.fromkeys(int(x) for x in dept_ids if int(x) > 0))
            if not clean_ids:
                raise BizError("请至少选择一个有效的企微部门节点")
            inc = True if include_children is None else bool(include_children)
            stats["mode"] = "partial"
            dept_map = await collect_depts(client, clean_ids, include_children=inc)
            dir_infos = await collect_members(client, clean_ids, dept_map, [], include_children=inc)
            synced_ids = set(dept_map) | set(clean_ids)
            if dept_map:
                await save_depts_cache(db, dept_map, replace_depts=False, mark_members_synced=synced_ids)
            await save_members_cache(db, dir_infos, replace_all=False, synced_dept_ids=synced_ids)
            stats["depts"] = len(synced_ids)
            stats["members"] = len(dir_infos)
            stats["synced_depts"] = sorted(synced_ids)
        else:
            scope_cfg = await sync_scope(db)
            source = scope_cfg["effective_source"]
            if source == "web":
                scope_users, scope_depts, scope_tags = [], list(scope_cfg["dept_ids"]), []
                inc = scope_cfg["include_children"] if include_children is None else bool(include_children)
            elif source == "env":
                scope_users, scope_depts, scope_tags = [], list(settings.wecom_sync_depts), list(settings.wecom_sync_tags)
                inc = True if include_children is None else bool(include_children)
            else:
                scope_users, scope_depts, scope_tags = await client.agent_scope()
                inc = True if include_children is None else bool(include_children)
            scope_users, scope_depts = await expand_tags(client, scope_users, scope_depts, scope_tags)

            if not scope_depts and not scope_users:
                stats["scope_empty"] = True
            else:
                dept_map = await collect_depts(client, scope_depts, include_children=inc)
                too_large = (
                    source == "agent_scope"
                    and not force
                    and (len(dept_map) > LARGE_SCOPE_DEPT_LIMIT or (1 in scope_depts and len(dept_map) > 5))
                )
                if too_large:
                    await save_depts_cache(db, dept_map, replace_depts=True, mark_members_synced=None)
                    stats["depts"] = len(dept_map)
                    stats["needs_scope_selection"] = True
                    if not is_daily:
                        stats["mode"] = "depts_only"
                        return stats
                    stats["mode"] = "bound_only"
                else:
                    dir_infos = await collect_members(client, scope_depts, dept_map, scope_users, include_children=inc)
                    synced_ids = set(dept_map) | set(scope_depts)
                    await save_depts_cache(db, dept_map, replace_depts=(source != "web"), mark_members_synced=synced_ids)
                    await save_members_cache(db, dir_infos, replace_all=True)
                    stats["depts"] = len(dept_map)
                    stats["members"] = len(dir_infos)
                    stats["synced_depts"] = sorted(synced_ids)

        infos.update(dir_infos)
        stats["bound"] = _bind_unbound_from_infos(users, dir_infos, used_wx)
        # 单部门节点增量同步仅核对本次拉到的成员，避免逐个串行查全公司无关账号导致耗时几十秒
        if stats["mode"] == "partial":
            targets = [u for u in users if u.active and u.wecom_userid and u.wecom_userid in infos]
        else:
            targets = [u for u in users if u.active and u.wecom_userid]
        stats["checked"] = len(targets)

        for u in targets:
            uid = u.wecom_userid
            if uid in infos:
                flag, info = "OK", infos[uid]
            else:
                flag, info = await fetch_user(client, uid)
            if flag == "NO_PRIVILEGE":
                stats["skipped"] += 1
                no_priv.append(u)
                continue
            if flag == "NOT_FOUND":
                deleted_uids.add(uid)
                cached = await db.get(WeComMember, uid)
                if cached:
                    cached.status, cached.in_scope = STATUS_QUIT, False
                continue
            assert info is not None
            infos[uid] = info
            if _is_gone(uid, info, deleted_uids):
                continue
            name = (info.get("name") or "").strip()
            pos = (info.get("position") or "").strip()
            emp_no = extract_emp_no(info)
            changed = False
            if name and u.name != name:
                u.name, changed = name, True
            if pos and u.title != pos:
                u.title, changed = pos, True
            if emp_no and u.emp_no != emp_no:
                u.emp_no, changed = emp_no, True
            stats["updated"] += int(changed)
    finally:
        if own:
            await client.close()

    # 直属上级：取企微 direct_leader 第一位，且仅当该上级也已在本系统白名单中启用、未离职、不会形成环路时更新
    by_wx_active = {u.wecom_userid: u for u in users if u.active and u.wecom_userid}
    changed_mgr: list[User] = []
    for u in targets:
        uid = u.wecom_userid
        info = infos.get(uid)
        if not info or _is_gone(uid, info, deleted_uids):
            continue
        leaders = [x for x in (info.get("direct_leader") or []) if x != uid]
        if not leaders:
            continue
        leader_uid = leaders[0]
        leader = by_wx_active.get(leader_uid)
        if not leader or _is_gone(leader_uid, infos.get(leader_uid), deleted_uids):
            continue
        if leader.id != u.manager_id and leader.id not in (await descendants(db, u.id)) | {u.id}:
            u.manager_id = leader.id
            await db.flush()
            stats["manager_set"] += 1
            changed_mgr.append(u)
    await db.flush()
    for u in changed_mgr:
        await emit_manager_changed(db, u)

    # 离职 / 停用（仅 60111 已删除 或 status in (2, 5)；60011 无权查看不误停用）
    for u in targets:
        uid = u.wecom_userid
        if not _is_gone(uid, infos.get(uid), deleted_uids):
            continue
        b = await check_offboard_blockers(db, u.id)
        if not any(b.values()):
            u.active = False
            stats["deactivated"] += 1
            continue
        stats["blocked"] += 1
        mgr = await db.get(User, u.manager_id) if u.manager_id else None
        todo_targets = [mgr.id] if (mgr and mgr.active) else [a.id for a in await users_with_role(db, "ADMIN")]
        for t in todo_targets:
            await add_todo(
                db,
                t,
                "OFFBOARD",
                f"{u.name} 已在企业微信离职或停用：{format_offboard_blockers(b)}"[:250],
                "user",
                u.id,
                dedupe=True,
            )

    if no_priv:
        stats["out_of_scope"] = [f"{u.name}({u.username})" for u in no_priv[:20]]
        log.warning(
            "wecom sync skipped %d users without privilege (60011): %s",
            len(no_priv),
            ", ".join(stats["out_of_scope"]),
        )
        names_txt = "、".join(u.name for u in no_priv[:5]) + ("等" if len(no_priv) > 5 else "")
        for a in await users_with_role(db, "ADMIN"):
            await add_todo(
                db,
                a.id,
                "SYNC_FAIL",
                f"企微同步跳过 {len(no_priv)} 个无权读取的账号（请检查应用可见范围）：{names_txt}"[:200],
                "job",
                2,
                dedupe=True,
            )
    elif stats["mode"] != "partial":
        await close_todos(db, "job", 2, ("SYNC_FAIL",))

    await db.flush()
    return stats


async def run_sync(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    dept_ids: list[int] | None = None,
    include_children: bool | None = None,
    only_bound_users: bool = False,
    force: bool = False,
    is_daily: bool = False,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    stats = await sync_contacts(
        db,
        client,
        dept_ids=dept_ids,
        include_children=include_children,
        only_bound_users=only_bound_users,
        force=force,
        is_daily=is_daily,
        client_factory=client_factory,
    )
    if not (stats.get("needs_scope_selection") and stats.get("mode") == "depts_only"):
        await save_job(db, JOB, last_run_at=clock.now(), last_result=json.dumps(stats, ensure_ascii=False))
    return stats


async def daily_sync(
    db: AsyncSession,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict | None:
    if not settings.wecom_enabled:
        return None
    try:
        async with db.begin_nested():
            return await run_sync(db, is_daily=True, client_factory=client_factory)
    except Exception as e:  # noqa: BLE001
        log.exception("wecom contact sync failed")
        for a in await users_with_role(db, "ADMIN"):
            await add_todo(db, a.id, "SYNC_FAIL", f"企业微信通讯录同步失败：{str(e)[:160]}", "job", 0, dedupe=True)
        return {"error": str(e)[:200]}

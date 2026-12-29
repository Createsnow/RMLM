"""企业微信通讯录同步编排（部门树 / 节点增量 / 已开通账号核对 / 离职处理）。"""
from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.errors import BizError
from ...db.models import User, WeComMember
from ..common import add_todo, close_todos, users_with_role
from ..hooks import emit_assignment_changed, emit_manager_changed
from ..policies.roles import descendants
from .availability import mark_complete, mark_incomplete
from .cache import (
    collect_depts,
    collect_members,
    expand_tags,
    extract_emp_no,
    save_depts_cache,
    save_members_cache,
)
from .client import DirectoryIncomplete, WeComClient, fetch_directory_user, fetch_user, make_client
from .constants import (
    ACTIVE_STATUSES,
    LARGE_SCOPE_DEPT_LIMIT,
    STATUS_ACTIVE,
    STATUS_DISABLED,
    STATUS_QUIT,
)
from .offboarding import apply_offboarding
from .scope import sync_scope
from .sync_task import execute_sync

log = logging.getLogger("rmlm.wecom")


async def sync_depts(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """仅同步企微可见范围内的部门树（不拉取成员，秒级完成），供管理员在网页选择需要同步的节点。"""
    async def run():
        result = await _fetch_tree(db, client, client_factory)
        return {"mode": "depts_only", **result}

    return await execute_sync(db, "depts_only", run)


async def _fetch_tree(db: AsyncSession, client: WeComClient | None, client_factory: Callable) -> dict:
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
            info = await fetch_directory_user(client, uid)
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


def _is_gone(uid: str, info: dict | None, deleted_uids: set[str]) -> bool:
    if uid in deleted_uids:
        return True
    return info is not None and int(info.get("status") or STATUS_ACTIVE) in (STATUS_DISABLED, STATUS_QUIT)


async def sync_contacts(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    scope_revision: str | None = None,
    dept_ids: list[int] | None = None,
    include_children: bool | None = None,
    only_bound_users: bool = False,
    force: bool = False,
    is_daily: bool = False,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """同步企微通讯录目录缓存 + 核对已开通账号（绝不自动新建系统账号）。"""
    if only_bound_users and dept_ids:
        raise BizError("仅核对账号时请勿指定部门")
    task = "bound_only" if only_bound_users else ("partial" if dept_ids else "full")

    async def run():
        if task == "full" and scope_revision is not None and scope_revision != (await sync_scope(db))["revision"]:
            raise BizError("同步范围已变更，请重新确认后再同步", 409)
        return await _sync_contacts_locked(
            db, client, dept_ids=dept_ids, include_children=include_children,
            only_bound_users=only_bound_users, force=force, is_daily=is_daily, client_factory=client_factory,
        )

    return await execute_sync(db, task, run, daily=is_daily, dept_ids=dept_ids, children=include_children is not False)


async def _read_directory(
    db: AsyncSession, client: WeComClient, stats: dict, *, dept_ids: list[int] | None,
    include_children: bool | None, force: bool, is_daily: bool,
) -> dict[str, dict]:
    """先收齐成员再替换快照。读取受限不等于该部门已清空。"""
    dir_infos = {}
    if dept_ids:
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
        await mark_complete(db, synced_ids)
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
            await mark_incomplete(db, None, True, "应用可见范围为空，请先确认企微授权")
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
                    return {}
                stats["mode"] = "bound_only"
            else:
                dir_infos = await collect_members(client, scope_depts, dept_map, scope_users, include_children=inc)
                synced_ids = set(dept_map) | set(scope_depts)
                await save_depts_cache(db, dept_map, replace_depts=(source != "web"), mark_members_synced=synced_ids)
                await save_members_cache(db, dir_infos, replace_all=True)
                await mark_complete(db)
                stats["depts"] = len(dept_map)
                stats["members"] = len(dir_infos)
                stats["synced_depts"] = sorted(synced_ids)

    return dir_infos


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
    infos: dict[str, dict] = {}
    deleted_uids: set[str] = set()
    no_priv: list[User] = []
    stats.update(directory_incomplete=False, directory_error=None, changes=[], invalid_members=[])
    try:
        if only_bound_users:
            stats["mode"] = "bound_only"
        else:
            try:
                infos = await _read_directory(
                    db, client, stats, dept_ids=dept_ids, include_children=include_children,
                    force=force, is_daily=is_daily,
                )
            except DirectoryIncomplete as exc:
                affected = await mark_incomplete(db, dept_ids, include_children is not False, str(exc))
                stats.update(directory_incomplete=True, directory_error=str(exc), incomplete_depts=affected)
                if stats["mode"] == "partial":
                    return stats
            if stats["mode"] == "depts_only":
                return stats

        # 同名只用于管理页提示候选。不能根据本次目录子集推断登录身份。
        # 单部门节点增量同步仅核对本次拉到的成员，避免逐个串行查全公司无关账号导致耗时几十秒
        if stats["mode"] == "partial":
            targets = [u for u in users if u.active and u.wecom_userid and u.wecom_userid in infos]
        else:
            targets = [u for u in users if u.active and u.wecom_userid]
        stats["checked"] = len(targets)
        directory_ids = set(infos)

        for u in targets:
            uid = u.wecom_userid
            if uid in infos:
                flag, info = "OK", infos[uid]
            else:
                flag, info = await fetch_user(client, uid)
            if flag == "INVALID":
                stats["skipped"] += 1
                stats["invalid_members"].append(f"{u.name}({u.username})")
                continue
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
            if uid not in directory_ids:
                cached = await db.get(WeComMember, uid)
                if cached and info.get("status") is not None:
                    cached.status = int(info["status"])
            if _is_gone(uid, info, deleted_uids):
                continue
            name = (info.get("name") or "").strip()
            pos = (info.get("position") or "").strip()
            emp_no = extract_emp_no(info)
            fields = []
            if name and u.name != name:
                u.name = name
                fields.append("name")
            if pos and u.title != pos:
                u.title = pos
                fields.append("title")
            if emp_no and u.emp_no != emp_no:
                u.emp_no = emp_no
                fields.append("emp_no")
            if fields:
                stats["updated"] += 1
                stats["changes"].append({"name": u.name, "username": u.username, "fields": fields})

        # 仅当候选上级确实变化且未随本次部门返回时，补查一次上级状态。
        by_wx_active = {u.wecom_userid: u for u in users if u.active and u.wecom_userid}
        checked_leaders = set()
        for u in targets:
            info = infos.get(u.wecom_userid)
            if not info or _is_gone(u.wecom_userid, info, deleted_uids):
                continue
            leader_uid = next((x for x in info.get("direct_leader") or [] if x), None)
            leader = by_wx_active.get(leader_uid)
            if (not leader or leader.id in (u.id, u.manager_id) or leader_uid in infos
                    or leader_uid in deleted_uids or leader_uid in checked_leaders or stats["mode"] != "partial"):
                continue
            checked_leaders.add(leader_uid)
            flag, detail = await fetch_user(client, leader_uid)
            if flag == "OK" and detail:
                infos[leader_uid] = detail
            elif flag == "NOT_FOUND":
                deleted_uids.add(leader_uid)
    finally:
        if own:
            await client.close()

    # 直属上级：取企微 direct_leader 第一位，且仅当该上级也已在本系统白名单中启用、未离职、不会形成环路时更新
    by_id = {u.id: u for u in users}
    changed_mgr: list[User] = []
    for u in targets:
        uid = u.wecom_userid
        info = infos.get(uid)
        if not info or _is_gone(uid, info, deleted_uids):
            continue
        leaders = [x for x in (info.get("direct_leader") or []) if x]
        if not leaders:
            continue
        leader_uid = leaders[0]
        leader = by_wx_active.get(leader_uid)
        if leader and leader.id == u.manager_id:
            continue
        if not leader or int(infos.get(leader_uid, {}).get("status") or 0) not in ACTIVE_STATUSES:
            stats["changes"].append({"name": u.name, "username": u.username,
                                     "manager_pending": leader.name if leader else leader_uid})
            continue
        if leader.id == u.id or leader.id in await descendants(db, u.id):
            stats["changes"].append({"name": u.name, "username": u.username,
                                     "manager_pending": leader.name, "cycle": True})
            continue
        previous = by_id.get(u.manager_id)
        stats["changes"].append({"name": u.name, "username": u.username,
                                 "old_manager": previous.name if previous else None,
                                 "new_manager": leader.name})
        u.manager_id = leader.id
        await db.flush()
        stats["manager_set"] += 1
        changed_mgr.append(u)
    await db.flush()
    stats.update(await apply_offboarding(db, users, targets, infos, deleted_uids, reconcile=not changed_mgr))
    for u in changed_mgr:
        await emit_manager_changed(db, u)
    if changed_mgr:
        await emit_assignment_changed(db)

    if no_priv:
        stats["out_of_scope"] = [f"{u.name}({u.username})" for u in no_priv]
        log.warning("wecom sync skipped %d users without privilege", len(no_priv))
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
    elif stats["mode"] != "partial" and not stats["invalid_members"]:
        await close_todos(db, "job", 2, ("SYNC_FAIL",))

    await db.flush()
    return stats


# 兼容既有入口。同步和结果状态在同一把锁内提交。
run_sync = sync_contacts


async def daily_sync(
    db: AsyncSession,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict | None:
    if not settings.wecom_enabled:
        return None
    try:
        return await run_sync(db, is_daily=True, client_factory=client_factory)
    except BizError as exc:
        if exc.status_code == 409:
            return {"busy": True}
        raise

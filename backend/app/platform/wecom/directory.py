"""企业微信通讯录缓存查询、状态汇总与点选开通系统账号。"""
from __future__ import annotations

import json
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...db.models import User, WeComMember
from ..common import get_job, kv_get
from ..hooks import manager_change_user_ids
from ..policies.roles import descendants
from .availability import is_stale, stale_scope
from .cache import CachedDept, load_depts_cache
from .constants import ACTIVE_STATUSES, JOB
from .offboarding import offboarding_status
from .scope import sync_scope

UserFormatter = Callable[[User, AsyncSession], dict]


def _default_user_dict(u: User, _db: AsyncSession) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "name": u.name,
        "title": u.title,
        "emp_no": u.emp_no,
        "manager_id": u.manager_id,
        "roles": sorted(u.role_set),
        "active": u.active,
        "frozen": u.frozen,
        "wecom_userid": u.wecom_userid,
    }


def suggest_username(emp_no: str | None, userid: str, taken: set[str]) -> str:
    """为企微成员生成默认系统登录账号：优先工号，其次企微 UserID；冲突时自动加序号。"""
    candidates = [x.strip() for x in (emp_no or "", userid or "") if x and x.strip()]
    base = candidates[0] if candidates else "user"
    for cand in candidates:
        if cand not in taken:
            return cand[:64]
    i = 2
    while True:
        cand = f"{base[:58]}_{i}"
        if cand not in taken:
            return cand
        i += 1


async def link_subordinates(db: AsyncSession, leader: User) -> int:
    """当某位上级新开通（或新绑定企微账号）时，自动回连此前已开通但尚未设置直属上级的企微下属。"""
    if not leader.active or not leader.wecom_userid:
        return 0
    stale = await stale_scope(db)
    query = select(WeComMember).where(
        WeComMember.direct_leader == leader.wecom_userid,
        WeComMember.in_scope.is_(True),
        WeComMember.status.in_(ACTIVE_STATUSES),
    )
    sub_wx = [m.userid for m in await db.scalars(query) if not is_stale(stale, m)]
    if not sub_wx:
        return 0
    subs = list(
        (
            await db.scalars(
                select(User).where(
                    User.active.is_(True),
                    User.manager_id.is_(None),
                    User.wecom_userid.in_(sub_wx),
                    User.id != leader.id,
                )
            )
        ).all()
    )
    if not subs:
        return 0

    linked = 0
    for sub in subs:
        if leader.id in (await descendants(db, sub.id)) | {sub.id}:
            continue
        sub.manager_id = leader.id
        await db.flush()
        manager_change_user_ids(db).add(sub.id)
        linked += 1
    return linked


def _dept_descendants(depts: list[CachedDept]) -> dict[int, set[int]]:
    children: dict[int, list[int]] = {}
    for d in depts:
        children.setdefault(d.parent_id, []).append(d.id)
    memo: dict[int, set[int]] = {}

    def walk(did: int, visiting: set[int]) -> set[int]:
        if did in memo:
            return memo[did]
        res = {did}
        visiting.add(did)
        for cid in children.get(did, []):
            if cid not in visiting:
                res |= walk(cid, visiting)
        visiting.discard(did)
        memo[did] = res
        return res

    for d in depts:
        walk(d.id, set())
    return memo


async def directory(
    db: AsyncSession,
    dept_id: int | None = None,
    include_children: bool = True,
    q: str = "",
    status_filter: str = "all",
    include_inactive: bool = False,
) -> dict:
    """读取缓存的企微部门树与成员列表，并标注每个成员在 RMLM 的开通状态与直属上级匹配结果。"""
    depts = await load_depts_cache(db)
    dept_by_id = {d.id: d for d in depts}
    sub_depts = _dept_descendants(depts)

    all_cached = (
        await db.execute(
            select(
                WeComMember.userid,
                WeComMember.name,
                WeComMember.emp_no,
                WeComMember.position,
                WeComMember.email,
                WeComMember.main_dept_id,
                WeComMember.dept_ids,
                WeComMember.direct_leader,
                WeComMember.status,
                WeComMember.in_scope,
            ).order_by(WeComMember.name.asc(), WeComMember.userid.asc())
        )
    ).all()
    member_name_by_uid = {m.userid: m.name for m in all_cached}
    pending = set((await offboarding_status(db))["offboard_pending_ids"])
    stale = await stale_scope(db)
    in_scope_members = [m for m in all_cached if m.in_scope]

    users = list((await db.scalars(select(User))).all())
    user_by_wx = {u.wecom_userid: u for u in users if u.wecom_userid}
    taken_usernames = {u.username for u in users}

    active_scope = [m for m in in_scope_members if m.status in ACTIVE_STATUSES]

    def _m_depts(m) -> list[int]:
        raw = m.dept_ids
        if raw:
            ds = [int(x) for x in raw if isinstance(x, int) or str(x).isdigit()]
            if ds:
                return ds
        return [m.main_dept_id] if m.main_dept_id else []

    scope_cfg = await sync_scope(db)
    configured_dept_ids: set[int] = set()
    if scope_cfg["effective_source"] in ("web", "env"):
        inc_cfg = scope_cfg["include_children"] if scope_cfg["effective_source"] == "web" else True
        for root_id in scope_cfg["effective_dept_ids"]:
            configured_dept_ids |= sub_depts.get(root_id, {root_id}) if inc_cfg else {root_id}

    parent_of = {d.id: d.parent_id for d in depts}
    dept_total: dict[int, int] = {}
    dept_bound: dict[int, int] = {}
    for m in active_scope:
        is_bound = m.userid in user_by_wx
        seen_anc: set[int] = set()
        for did in _m_depts(m):
            cur = did
            while cur and cur in dept_by_id and cur not in seen_anc:
                seen_anc.add(cur)
                cur = parent_of.get(cur, 0)
        for anc in seen_anc:
            dept_total[anc] = dept_total.get(anc, 0) + 1
            if is_bound:
                dept_bound[anc] = dept_bound.get(anc, 0) + 1

    dept_out = []
    for d in depts:
        total_cnt = dept_total.get(d.id, 0)
        bound_cnt = dept_bound.get(d.id, 0)
        dept_out.append({
            "id": d.id,
            "name": d.name,
            "parent_id": d.parent_id,
            "sort_order": d.sort_order,
            "member_count": total_cnt,
            "bound_count": bound_cnt,
            "unbound_count": total_cnt - bound_cnt,
            "members_synced_at": d.members_synced_at.isoformat(sep=" ", timespec="seconds") if d.members_synced_at else None,
            "in_sync_scope": (d.id in configured_dept_ids) if configured_dept_ids else True,
        })

    kw = (q or "").strip().lower()
    allowed_depts = None
    if dept_id is not None:
        allowed_depts = sub_depts.get(dept_id, {dept_id}) if include_children else {dept_id}

    members_out = []
    for m in in_scope_members:
        if not include_inactive and m.status not in ACTIVE_STATUSES:
            continue
        m_depts = _m_depts(m)
        if allowed_depts is not None and not any(x in allowed_depts for x in m_depts):
            continue
        u = user_by_wx.get(m.userid)
        provisioned = u is not None
        if status_filter == "unbound" and provisioned:
            continue
        if status_filter == "bound" and not provisioned:
            continue
        if kw:
            hay = " ".join(
                filter(None, [m.name, m.emp_no, m.userid, m.position, m.email, u.username if u else None])
            ).lower()
            if kw not in hay:
                continue

        leader_uid = m.direct_leader
        leader_user = user_by_wx.get(leader_uid) if leader_uid else None
        leader_name = (
            (leader_user.name if leader_user else None)
            or (member_name_by_uid.get(leader_uid) if leader_uid else None)
            or leader_uid
        )

        members_out.append({
            "userid": m.userid,
            "name": m.name,
            "emp_no": m.emp_no,
            "position": m.position,
            "email": m.email,
            "main_dept_id": m.main_dept_id,
            "dept_ids": m_depts,
            "dept_names": [dept_by_id[x].name for x in m_depts if x in dept_by_id],
            "direct_leader": leader_uid,
            "direct_leader_name": leader_name,
            "direct_leader_user_id": leader_user.id if (
                leader_user and leader_user.active and leader_user.id not in pending
            ) else None,
            "status": m.status,
            "provisioned": provisioned,
            "stale": is_stale(stale, m),
            "user_id": u.id if u else None,
            "username": u.username if u else None,
            "user_active": u.active if u else None,
            "suggested_username": u.username if u else suggest_username(m.emp_no, m.userid, taken_usernames),
        })

    bound_total = sum(1 for m in active_scope if m.userid in user_by_wx)
    return {
        "depts": dept_out,
        "members": members_out,
        "total_members": len(active_scope),
        "bound_total": bound_total,
        "unbound_total": len(active_scope) - bound_total,
        "sync_scope": scope_cfg,
        "last_run_at": (await kv_get(db, "wecom_sync_times") or {}).get("directory_at"),
        "directory_stale": stale,
    }


async def status(db: AsyncSession) -> dict:
    jr = await get_job(db, JOB)
    depts = await load_depts_cache(db)
    dept_count = len(depts)
    synced_dept_count = sum(1 for d in depts if d.members_synced_at is not None)
    in_scope_active = list(
        (
            await db.scalars(
                select(WeComMember.userid).where(
                    WeComMember.in_scope.is_(True),
                    WeComMember.status.in_(ACTIVE_STATUSES),
                )
            )
        ).all()
    )
    bound_wx = set((await db.scalars(select(User.wecom_userid).where(User.wecom_userid.is_not(None)))).all())
    # 姓名只能提示候选，实际绑定必须由管理员明确选择系统账号和企微成员。
    candidates = select(WeComMember.name).where(
        WeComMember.in_scope.is_(True), WeComMember.status.in_(ACTIVE_STATUSES),
        ~select(User.id).where(User.wecom_userid == WeComMember.userid).exists(),
    )
    pending = select(User.id).where(
        User.active.is_(True), User.wecom_userid.is_(None), User.name.in_(candidates),
    )
    pending_ids = list(await db.scalars(pending))
    unbound_count = sum(1 for uid in in_scope_active if uid not in bound_wx)
    scope_cfg = await sync_scope(db)
    return {
        "configured": settings.wecom_enabled,
        **await offboarding_status(db),
        "sync_depts": scope_cfg["effective_dept_ids"],
        "sync_tags": settings.wecom_sync_tags,
        "scope": scope_cfg,
        "dept_count": dept_count,
        "synced_dept_count": synced_dept_count,
        "member_count": len(in_scope_active),
        "unbound_count": unbound_count,
        "candidate_user_ids": pending_ids,
        "directory_stale": await stale_scope(db),
        "sync_times": await kv_get(db, "wecom_sync_times") or {},
        "material_sync": await kv_get(db, "k3_material_attempt") or {},
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
        "last_result": json.loads(jr.last_result) if jr and jr.last_result else None,
    }

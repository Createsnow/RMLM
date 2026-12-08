"""企业微信通讯录缓存查询、状态汇总与点选开通系统账号。"""
from __future__ import annotations

import json
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...errors import BizError
from ...models import User, WeComMember
from ...policies.roles import ROLES, descendants
from ...security import default_initial_password, hash_password
from ..common import get_job
from ..hooks import emit_manager_changed
from .cache import CachedDept, load_depts_cache
from .constants import ACTIVE_STATUSES, JOB
from .scope import sync_scope

UserFormatter = Callable[[User, Session], dict]


def _default_user_dict(u: User, _db: Session) -> dict:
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


def link_subordinates(db: Session, leader: User) -> int:
    """当某位上级新开通（或新绑定企微账号）时，自动回连此前已开通但尚未设置直属上级的企微下属。"""
    if not leader.active or not leader.wecom_userid:
        return 0
    sub_wx = list(db.scalars(select(WeComMember.userid).where(WeComMember.direct_leader == leader.wecom_userid)))
    if not sub_wx:
        return 0
    subs = list(
        db.scalars(
            select(User).where(
                User.active.is_(True),
                User.manager_id.is_(None),
                User.wecom_userid.in_(sub_wx),
                User.id != leader.id,
            )
        )
    )
    if not subs:
        return 0

    linked = 0
    for sub in subs:
        if leader.id in descendants(db, sub.id) | {sub.id}:
            continue
        sub.manager_id = leader.id
        db.flush()
        emit_manager_changed(db, sub)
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


def directory(
    db: Session,
    dept_id: int | None = None,
    include_children: bool = True,
    q: str = "",
    status_filter: str = "all",
    include_inactive: bool = False,
) -> dict:
    """读取缓存的企微部门树与成员列表，并标注每个成员在 RMLM 的开通状态与直属上级匹配结果。"""
    depts = load_depts_cache(db)
    dept_by_id = {d.id: d for d in depts}
    sub_depts = _dept_descendants(depts)

    all_cached = list(db.scalars(select(WeComMember).order_by(WeComMember.name.asc(), WeComMember.userid.asc())))
    member_by_uid = {m.userid: m for m in all_cached}
    in_scope_members = [m for m in all_cached if m.in_scope]

    users = list(db.scalars(select(User)))
    user_by_wx = {u.wecom_userid: u for u in users if u.wecom_userid}
    taken_usernames = {u.username for u in users}

    active_scope = [m for m in in_scope_members if m.status in ACTIVE_STATUSES]

    def _m_depts(m: WeComMember) -> list[int]:
        ds = [int(x) for x in (m.dept_ids or []) if str(x).isdigit()]
        if not ds and m.main_dept_id:
            ds = [m.main_dept_id]
        return ds

    scope_cfg = sync_scope(db)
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
        leader_cached = member_by_uid.get(leader_uid) if leader_uid else None
        leader_name = (
            (leader_user.name if leader_user else None)
            or (leader_cached.name if leader_cached else None)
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
            "direct_leader_user_id": leader_user.id if (leader_user and leader_user.active) else None,
            "status": m.status,
            "provisioned": provisioned,
            "user_id": u.id if u else None,
            "username": u.username if u else None,
            "user_active": u.active if u else None,
            "suggested_username": u.username if u else suggest_username(m.emp_no, m.userid, taken_usernames),
        })

    jr = get_job(db, JOB)
    bound_total = sum(1 for m in active_scope if m.userid in user_by_wx)
    return {
        "depts": dept_out,
        "members": members_out,
        "total_members": len(active_scope),
        "bound_total": bound_total,
        "unbound_total": len(active_scope) - bound_total,
        "sync_scope": scope_cfg,
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
    }


def provision_members(
    db: Session,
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

    members = {m.userid: m for m in db.scalars(select(WeComMember).where(WeComMember.userid.in_(uids)))}
    if single and uids[0] not in members:
        raise BizError("企微通讯录中未找到该成员，请先同步企微通讯录")

    existing_users = list(db.scalars(select(User)))
    by_wx = {u.wecom_userid: u for u in existing_users if u.wecom_userid}
    taken_usernames = {u.username for u in existing_users}

    if single and manager_id is not None:
        mgr = db.get(User, manager_id)
        if not mgr:
            raise BizError("直属上级不存在")

    custom_pw = (password or "").strip()
    custom_pw_hash = hash_password(custom_pw) if custom_pw else None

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
        user_pw_hash = custom_pw_hash or hash_password(user_raw_pw)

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

    db.flush()

    for u, m in created_pairs:
        if single and manager_id is not None:
            if manager_id == u.id or manager_id in descendants(db, u.id):
                raise BizError("直属上级不能是本人或其下属")
            u.manager_id = manager_id
            db.flush()
            continue
        if m.direct_leader:
            leader = by_wx.get(m.direct_leader)
            if leader and leader.active and leader.id != u.id and leader.id not in descendants(db, u.id):
                u.manager_id = leader.id
                db.flush()

    linked_total = 0
    for u, _ in created_pairs:
        linked_total += link_subordinates(db, u)

    fmt = format_user or _default_user_dict
    pw_label = custom_pw or (created_pws[0] if len(created_pws) == 1 else "adt#+工号")
    return {
        "created": len(created_pairs),
        "skipped": skipped,
        "linked_subordinates": linked_total,
        "initial_password": pw_label,
        "users": [fmt(u, db) for u, _ in created_pairs],
    }


def status(db: Session) -> dict:
    jr = get_job(db, JOB)
    depts = load_depts_cache(db)
    dept_count = len(depts)
    synced_dept_count = sum(1 for d in depts if d.members_synced_at is not None)
    in_scope_active = list(
        db.scalars(
            select(WeComMember.userid).where(
                WeComMember.in_scope.is_(True),
                WeComMember.status.in_(ACTIVE_STATUSES),
            )
        )
    )
    bound_wx = {x for x in db.scalars(select(User.wecom_userid).where(User.wecom_userid.is_not(None)))}
    unbound_count = sum(1 for uid in in_scope_active if uid not in bound_wx)
    scope_cfg = sync_scope(db)
    return {
        "configured": settings.wecom_enabled,
        "sync_depts": scope_cfg["effective_dept_ids"],
        "sync_tags": settings.wecom_sync_tags,
        "scope": scope_cfg,
        "dept_count": dept_count,
        "synced_dept_count": synced_dept_count,
        "member_count": len(in_scope_active),
        "unbound_count": unbound_count,
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
        "last_result": json.loads(jr.last_result) if jr and jr.last_result else None,
    }

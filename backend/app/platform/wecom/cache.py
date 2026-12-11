"""企业微信通讯录拉取与本地目录缓存写入（部门树存 sys_setting key=wecom_depts，成员存 wecom_member）。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import clock
from ...core.config import settings
from ...db.models import WeComMember
from ..common import kv_get, kv_set
from .client import WeComClient, fetch_user
from .constants import DEFAULT_EMP_NO_ATTRS, NO_PRIVILEGE, STATUS_ACTIVE, WeComError

log = logging.getLogger("rmlm.wecom")

DEPTS_CACHE_KEY = "wecom_depts"


@dataclass
class CachedDept:
    id: int
    name: str
    parent_id: int = 0
    sort_order: int = 0
    synced_at: datetime | None = None
    members_synced_at: datetime | None = None


def _parse_dt(raw: str | None) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


async def load_depts_cache(db: AsyncSession) -> list[CachedDept]:
    """读取缓存的企微部门树，按 sort_order 降序、id 升序排列。"""
    raw = await kv_get(db, DEPTS_CACHE_KEY)
    if not isinstance(raw, list):
        return []
    out: list[CachedDept] = []
    for item in raw:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        out.append(
            CachedDept(
                id=int(item["id"]),
                name=str(item.get("name") or ""),
                parent_id=int(item.get("parent_id") or 0),
                sort_order=int(item.get("sort_order") or 0),
                synced_at=_parse_dt(item.get("synced_at")),
                members_synced_at=_parse_dt(item.get("members_synced_at")),
            )
        )
    out.sort(key=lambda d: (-d.sort_order, d.id))
    return out


def extract_emp_no(info: dict) -> str | None:
    """从企微成员详情中提取工号：优先匹配 extattr.attrs（其次 external_profile.external_attr）里的自定义字段。"""
    raw_attrs: list = []
    ext = info.get("extattr")
    if isinstance(ext, dict) and isinstance(ext.get("attrs"), list):
        raw_attrs.extend(ext["attrs"])
    eprof = info.get("external_profile")
    if isinstance(eprof, dict) and isinstance(eprof.get("external_attr"), list):
        raw_attrs.extend(eprof["external_attr"])
    if not raw_attrs:
        return None

    custom = [x.strip().lower() for x in settings.wecom_emp_no_attr.split(",") if x.strip()]
    wanted = custom + [x.lower() for x in DEFAULT_EMP_NO_ATTRS]

    def _val(attr: dict) -> str:
        if attr.get("type") not in (None, 0):
            return ""
        text_obj = attr.get("text")
        v = text_obj.get("value") if isinstance(text_obj, dict) else None
        if not v:
            v = attr.get("value")
        return str(v).strip() if v is not None else ""

    by_name: dict[str, str] = {}
    for attr in raw_attrs:
        if not isinstance(attr, dict):
            continue
        k = str(attr.get("name") or "").strip().lower()
        v = _val(attr)
        if k and v and k not in by_name:
            by_name[k] = v
    for w in wanted:
        if w in by_name:
            return by_name[w][:32]
    for k, v in by_name.items():
        if "工号" in k:
            return v[:32]
    return None


async def expand_tags(
    client: WeComClient,
    scope_users: list[str],
    scope_depts: list[int],
    scope_tags: list[int],
) -> tuple[list[str], list[int]]:
    users = list(scope_users)
    depts = list(scope_depts)
    for tid in scope_tags:
        try:
            t_users, t_parties = await client.tag_users(tid)
        except WeComError as e:
            if e.code == NO_PRIVILEGE:
                log.warning("wecom tag/get %s skipped (60011)", tid)
                continue
            raise
        users.extend(t_users)
        depts.extend(t_parties)
    return list(dict.fromkeys(users)), list(dict.fromkeys(depts))


async def collect_depts(client: WeComClient, scope_depts: list[int], include_children: bool = True) -> dict[int, dict]:
    """拉取指定部门节点（可选含子部门）的部门架构，不拉取成员详情。"""
    dept_map: dict[int, dict] = {}
    for did in scope_depts:
        if include_children:
            try:
                rows = await client.list_departments(did)
            except WeComError as e:
                if e.code == NO_PRIVILEGE:
                    log.warning("wecom list_departments %s skipped (60011)", did)
                    continue
                raise
            for d in rows:
                cur = dept_map.get(d["id"])
                if cur is None or (cur["name"].startswith("部门 ") and not d["name"].startswith("部门 ")):
                    dept_map[d["id"]] = d
        if did not in dept_map:
            single = await client.get_department(did)
            if single:
                dept_map[did] = single
    return dept_map


def _minimal_roots(root_depts: list[int], dept_map: dict[int, dict]) -> list[int]:
    """在已拉取的部门树中去掉已被祖先覆盖的子根节点，避免重复递归拉取。"""
    root_set = set(root_depts)
    out: list[int] = []
    for did in root_depts:
        cur = dept_map.get(did)
        covered = False
        seen = {did}
        while cur and cur.get("parentid"):
            pid = int(cur["parentid"])
            if pid in seen:
                break
            seen.add(pid)
            if pid in root_set:
                covered = True
                break
            cur = dept_map.get(pid)
        if not covered:
            out.append(did)
    return out


def _subtree_ids(root_id: int, dept_map: dict[int, dict]) -> set[int]:
    children: dict[int, list[int]] = {}
    for d in dept_map.values():
        children.setdefault(int(d.get("parentid") or 0), []).append(d["id"])
    res = {root_id}
    stack = [root_id]
    while stack:
        cur = stack.pop()
        for cid in children.get(cur, []):
            if cid not in res:
                res.add(cid)
                stack.append(cid)
    return res


def _merge_member_rows(member_map: dict[str, dict], rows: list[dict], fallback_dept: int | None = None) -> None:
    for raw in rows:
        uid = (raw.get("userid") or "").strip()
        if not uid:
            continue
        if uid not in member_map:
            info = dict(raw)
            if not info.get("department") and fallback_dept is not None:
                info["department"] = [fallback_dept]
            member_map[uid] = info
        else:
            depts = [int(x) for x in (member_map[uid].get("department") or []) if str(x).isdigit()]
            raw_depts = [int(x) for x in (raw.get("department") or []) if str(x).isdigit()]
            if not raw_depts and fallback_dept is not None:
                raw_depts = [fallback_dept]
            changed = False
            for d in raw_depts:
                if d not in depts:
                    depts.append(d)
                    changed = True
            if changed:
                member_map[uid]["department"] = depts


async def collect_members(
    client: WeComClient,
    scope_depts: list[int],
    dept_map: dict[int, dict],
    scope_users: list[str],
    include_children: bool = True,
) -> dict[str, dict]:
    """按选定部门节点与单独授权成员拉取成员详情。"""
    member_map: dict[str, dict] = {}
    all_depts = sorted(set(dept_map) | set(scope_depts))
    can_recursive = include_children and hasattr(client, "department_users_recursive") and len(all_depts) > len(scope_depts)
    if can_recursive:
        roots = _minimal_roots(scope_depts, dept_map)
        covered: set[int] = set()
        for rid in roots:
            sub_ids = _subtree_ids(rid, dept_map) & set(all_depts)
            rows = await client.department_users_recursive(rid)
            if rows:
                if rid not in dept_map:
                    dept_map[rid] = {"id": rid, "name": f"部门 {rid}", "parentid": 0, "order": 0}
                _merge_member_rows(member_map, rows, fallback_dept=rid)
                covered |= sub_ids
            else:
                for did in sorted(sub_ids):
                    d_rows = await client.department_users(did)
                    if d_rows and did not in dept_map:
                        dept_map[did] = {"id": did, "name": f"部门 {did}", "parentid": 0, "order": 0}
                    _merge_member_rows(member_map, d_rows, fallback_dept=did)
                    covered.add(did)
        for did in sorted(set(all_depts) - covered):
            d_rows = await client.department_users(did)
            if d_rows and did not in dept_map:
                dept_map[did] = {"id": did, "name": f"部门 {did}", "parentid": 0, "order": 0}
            _merge_member_rows(member_map, d_rows, fallback_dept=did)
    else:
        for did in all_depts:
            rows = await client.department_users(did)
            if rows and did not in dept_map:
                dept_map[did] = {"id": did, "name": f"部门 {did}", "parentid": 0, "order": 0}
            _merge_member_rows(member_map, rows, fallback_dept=did)

    for uid in scope_users:
        if uid in member_map:
            continue
        flag, info = await fetch_user(client, uid)
        if flag != "OK" or info is None:
            continue
        member_map[uid] = info
        for d in info.get("department") or []:
            if str(d).isdigit() and int(d) not in dept_map:
                detail = await client.get_department(int(d))
                if detail:
                    dept_map[detail["id"]] = detail
    return member_map


async def save_depts_cache(
    db: AsyncSession,
    dept_map: dict[int, dict],
    *,
    replace_depts: bool,
    mark_members_synced: set[int] | None = None,
) -> None:
    """更新企微部门树缓存（存 sys_setting key=wecom_depts）；保留未涉及部门的 members_synced_at 时间戳。"""
    now = clock.now()
    synced_set = mark_members_synced or set()
    existing_depts = {d.id: d for d in await load_depts_cache(db)}
    merged: dict[int, CachedDept] = {} if replace_depts else dict(existing_depts)
    for did, d in dept_map.items():
        prev = existing_depts.get(did)
        ms_at = now if did in synced_set else (prev.members_synced_at if prev else None)
        merged[did] = CachedDept(
            id=did,
            name=d["name"][:128],
            parent_id=int(d.get("parentid") or 0),
            sort_order=int(d.get("order") or 0),
            synced_at=now,
            members_synced_at=ms_at,
        )
    payload = [
        {
            "id": d.id,
            "name": d.name,
            "parent_id": d.parent_id,
            "sort_order": d.sort_order,
            "synced_at": d.synced_at.isoformat() if d.synced_at else None,
            "members_synced_at": d.members_synced_at.isoformat() if d.members_synced_at else None,
        }
        for d in sorted(merged.values(), key=lambda x: (-x.sort_order, x.id))
    ]
    await kv_set(db, DEPTS_CACHE_KEY, payload)


async def save_members_cache(
    db: AsyncSession,
    member_map: dict[str, dict],
    *,
    replace_all: bool,
    synced_dept_ids: set[int] | None = None,
) -> None:
    """写入企微成员目录缓存（绝不自动新建系统账号）。"""
    now = clock.now()
    existing_members = {m.userid: m for m in (await db.scalars(select(WeComMember))).all()}
    for uid, info in member_map.items():
        name = (info.get("name") or "").strip() or uid
        emp_no = extract_emp_no(info)
        pos = (info.get("position") or "").strip()[:64] or None
        email = (info.get("biz_mail") or info.get("email") or "").strip()[:128] or None
        dept_ids = list(dict.fromkeys(int(x) for x in (info.get("department") or []) if str(x).isdigit()))
        raw_main = info.get("main_department")
        main_dept = (
            int(raw_main)
            if str(raw_main or "").isdigit() and int(raw_main) > 0
            else (dept_ids[0] if dept_ids else None)
        )
        leaders = [x for x in (info.get("direct_leader") or []) if x and x != uid]
        leader = leaders[0][:64] if leaders else None
        st = int(info.get("status") or STATUS_ACTIVE)
        row = existing_members.get(uid)
        if row is None:
            db.add(
                WeComMember(
                    userid=uid[:64],
                    name=name[:64],
                    emp_no=emp_no,
                    position=pos,
                    email=email,
                    main_dept_id=main_dept,
                    dept_ids=dept_ids,
                    direct_leader=leader,
                    status=st,
                    in_scope=True,
                    synced_at=now,
                )
            )
        else:
            row.name = name[:64]
            if emp_no is not None:
                row.emp_no = emp_no
            row.position = pos
            if email is not None:
                row.email = email
            row.main_dept_id = main_dept
            row.dept_ids = dept_ids
            row.direct_leader = leader
            row.status = st
            row.in_scope = True
            row.synced_at = now
    if replace_all:
        for uid, row in existing_members.items():
            if uid not in member_map:
                row.in_scope = False
    elif synced_dept_ids:
        for uid, row in existing_members.items():
            if uid in member_map or not row.in_scope:
                continue
            old_depts = [int(x) for x in (row.dept_ids or []) if str(x).isdigit()]
            if not old_depts and row.main_dept_id:
                old_depts = [row.main_dept_id]
            if not any(d in synced_dept_ids for d in old_depts):
                continue
            remaining = [d for d in old_depts if d not in synced_dept_ids]
            if remaining:
                row.dept_ids = remaining
                if row.main_dept_id in synced_dept_ids:
                    row.main_dept_id = remaining[0]
            else:
                row.in_scope = False
    await db.flush()

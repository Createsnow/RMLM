"""目录快照可用性。失败保留原成员，开通和回连关系只采信读取完整的范围。"""
from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession

from ...db.models import SysSetting, WeComMember
from ..common import kv_get, kv_set
from .cache import load_depts_cache

STALE_KEY = "wecom_directory_stale"


async def stale_scope(db: AsyncSession, *, current: bool = False) -> dict:
    if current:
        # 提交时与成员记录一样做当前读，避免沿用鉴权时的旧事务快照。
        row = await db.get(SysSetting, STALE_KEY, with_for_update={"read": True}, populate_existing=True)
        return json.loads(row.value) if row else {}
    return await kv_get(db, STALE_KEY) or {}


def is_stale(scope: dict, member: WeComMember) -> bool:
    if not scope:
        return False
    ids = member.dept_ids or ([member.main_dept_id] if member.main_dept_id else [])
    if scope.get("all"):
        return not any(d in scope.get("recovered", []) for d in ids)
    return any(d in scope["dept_ids"] for d in ids)


async def member_stale(db: AsyncSession, member: WeComMember) -> bool:
    return is_stale(await stale_scope(db, current=True), member)


async def mark_incomplete(db: AsyncSession, roots: list[int] | None, children: bool, reason: str) -> list[int]:
    """全范围写入只有全部读取完成才生效。单节点失败则只冻结该次涉及的旧子树。"""
    if not roots:
        await kv_set(db, STALE_KEY, {"all": True, "reason": reason})
        return []
    ids = set(roots)
    if children:
        by_parent: dict[int, list[int]] = {}
        for d in await load_depts_cache(db):
            by_parent.setdefault(d.parent_id, []).append(d.id)
        stack = list(ids)
        while stack:
            for child in by_parent.get(stack.pop(), []):
                if child not in ids:
                    ids.add(child)
                    stack.append(child)
    scope = await stale_scope(db)
    if scope.get("all"):
        scope["recovered"] = sorted(set(scope.get("recovered", [])) - ids)
    else:
        scope["dept_ids"] = sorted(set(scope.get("dept_ids", [])) | ids)
    scope["reason"] = reason
    await kv_set(db, STALE_KEY, scope)
    return sorted(ids)


async def mark_complete(db: AsyncSession, partial_ids: set[int] | None = None) -> None:
    scope = await stale_scope(db)
    if not scope:
        return
    if partial_ids is None:
        scope = {}
    elif scope.get("all"):
        scope["recovered"] = sorted(set(scope.get("recovered", [])) | partial_ids)
    else:
        scope["dept_ids"] = sorted(set(scope["dept_ids"]) - partial_ids)
        if not scope["dept_ids"]:
            scope = {}
    await kv_set(db, STALE_KEY, scope)

"""企业微信通讯录同步范围配置（sys_setting 读写）。"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.errors import BizError
from ...db.models import SysSetting
from ..common import kv_get
from .constants import SCOPE_CHILDREN_KEY, SCOPE_DEPTS_KEY


def parse_int_ids(raw: str | None) -> list[int]:
    if not raw:
        return []
    text = raw.strip()
    if not text:
        return []
    items: list = []
    if text.startswith("["):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                items = loaded
        except ValueError:
            items = []
    else:
        items = [p.strip() for p in text.split(",") if p.strip()]
    out: list[int] = []
    for x in items:
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if v > 0 and v not in out:
            out.append(v)
    return out


async def sync_scope(db: AsyncSession) -> dict:
    """读取当前企微同步范围设置（优先级：网页配置 > .env WECOM_SYNC_DEPTS/TAGS > 应用可见范围）。"""
    rows = {
        r.key: r.value
        for r in (await db.scalars(select(SysSetting).where(SysSetting.key.in_((SCOPE_DEPTS_KEY, SCOPE_CHILDREN_KEY))))).all()
    }
    web_depts = parse_int_ids(rows.get(SCOPE_DEPTS_KEY))
    include_children = rows.get(SCOPE_CHILDREN_KEY, "1") != "0"
    env_depts = list(settings.wecom_sync_depts)
    env_tags = list(settings.wecom_sync_tags)
    if web_depts:
        source = "web"
        effective_depts = web_depts
    elif env_depts or env_tags:
        source = "env"
        effective_depts = env_depts
    else:
        source = "agent_scope"
        effective_depts = []
    dept_names: dict[str, str] = {}
    if effective_depts:
        want = set(effective_depts)
        for d in (await kv_get(db, "wecom_depts") or []):
            if isinstance(d, dict) and d.get("id") in want:
                dept_names[str(d["id"])] = str(d.get("name") or "")
    return {
        # 确认弹窗与实际拉取使用同一套配置，切换节点、子部门选项或来源后需重新确认。
        "revision": json.dumps([source, effective_depts, include_children if web_depts else True,
                                env_tags if source == "env" else []], separators=(",", ":")),
        "dept_ids": web_depts,
        "include_children": include_children,
        "env_dept_ids": env_depts,
        "env_tag_ids": env_tags,
        "effective_source": source,
        "effective_dept_ids": effective_depts,
        "dept_names": dept_names,
    }


async def save_sync_scope(db: AsyncSession, user_id: int, dept_ids: list[int], include_children: bool = True) -> dict:
    """保存网页配置的企微同步部门节点（空列表表示清除网页覆盖，退回 .env 或应用可见范围）。"""
    clean: list[int] = []
    for x in dept_ids:
        try:
            v = int(x)
        except (TypeError, ValueError):
            raise BizError(f"无效的部门 ID：{x}") from None
        if v <= 0:
            raise BizError(f"无效的部门 ID：{x}")
        if v not in clean:
            clean.append(v)
    payloads = (
        (SCOPE_DEPTS_KEY, json.dumps(clean)),
        (SCOPE_CHILDREN_KEY, "1" if include_children else "0"),
    )
    for key, value in payloads:
        row = await db.get(SysSetting, key)
        if row is None:
            db.add(SysSetting(key=key, value=value, updated_by=user_id))
        else:
            row.value, row.updated_by = value, user_id
    await db.flush()
    return await sync_scope(db)

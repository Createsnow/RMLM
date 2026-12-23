"""逐条实时卡的投递记录。一条待办可能同时发给责任人和多位抄送人。"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...db.models import SysSetting, Todo
from .constants import MAX_TRIES


def _key(t: Todo) -> str:
    return f"wecom:card:partial:{t.id}"


class RealtimeBatch:
    """只在部分成功、仍需重试时暂存回执。每次重试先按当前权限重新选人，再扣除成功的账号。"""

    def __init__(self):
        self.rows: dict[str, SysSetting] = {}
        self.received: dict[int, set[str]] = defaultdict(set)
        self.touched: dict[int, Todo] = {}
        self.failed: set[int] = set()

    async def load(self, db: AsyncSession, todos: Iterable[Todo]) -> None:
        retries = {_key(t): t for t in todos if t.push_tries}
        if not retries:
            return
        for row in await db.scalars(select(SysSetting).where(SysSetting.key.in_(retries))):
            self.rows[row.key] = row
            todo = retries[row.key]
            data = json.loads(row.value)
            if data.get("created") == str(todo.created_at):
                self.received[todo.id].update(data["received"])

    def pending(self, wx_uid: str, group: list[Todo]) -> list[Todo]:
        account = hashlib.sha256(wx_uid.encode()).hexdigest()
        pending = []
        for t in group:
            self.touched[t.id] = t
            if account not in self.received[t.id]:
                pending.append(t)
        return pending

    def success(self, wx_uid: str, group: list[Todo]) -> None:
        account = hashlib.sha256(wx_uid.encode()).hexdigest()
        for t in group:
            self.received[t.id].add(account)

    def failure(self, group: list[Todo]) -> None:
        self.failed.update(t.id for t in group)

    async def finish(self, db: AsyncSession) -> None:
        for tid, t in self.touched.items():
            if tid in self.failed:
                t.push_tries += 1
                t.push_state = "FAIL" if t.push_tries >= MAX_TRIES else "PENDING"
            else:
                t.push_state = "SENT"
            if t.push_state == "PENDING" and self.received[tid]:
                key = _key(t)
                row = self.rows.pop(key, None) or SysSetting(key=key)
                row.value = json.dumps({"created": str(t.created_at), "received": sorted(self.received[tid])})
                db.add(row)
        for row in self.rows.values():
            await db.delete(row)
        await db.flush()

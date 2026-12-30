"""各实时通道共用的升级卡分组、分页和来源摘要。"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from ...db.models import Todo


def is_upgrade(t: Todo) -> bool:
    # 原生待办的首次派单、24 小时审批升级和没有来源的普通通知不参与。
    if not (t.parent_id and t.ref_type and t.ref_id is not None and t.created_at) or t.kind == "APPROVE":
        return False
    return t.level == 2 or (t.is_notice and t.title.startswith("【三级挂账】"))


async def read_batch(
    db: AsyncSession, state: str, ids: list[int] | None = None, limit: int = 500,
    *, has_copies: Callable[[Todo], Awaitable[bool]] | None = None,
) -> list[Todo]:
    """只补齐首批已选中的升级事项。抄送人可能属于同一事项的多个收件组。"""
    stmt = select(Todo).where(Todo.push_state == state).order_by(Todo.id)
    if ids is not None:
        stmt = stmt.where(Todo.id.in_(ids))
    rows = list(await db.scalars(stmt.limit(limit)))
    if len(rows) < limit:
        return rows
    started = [t for t in rows if is_upgrade(t)]
    keys = {(t.ref_type, t.ref_id, t.created_at, t.kind, t.level, t.is_notice) for t in started}
    if keys:
        more = stmt.where(
            Todo.id > rows[-1].id,
            Todo.parent_id.is_not(None),
            tuple_(Todo.ref_type, Todo.ref_id, Todo.created_at, Todo.kind, Todo.level, Todo.is_notice).in_(keys),
        )
        candidates = [t for t in await db.scalars(more) if is_upgrade(t)]
        if not candidates:
            return rows
        # 同单的其他原事件、无共同抄送人的其他接收组保留给下一页。
        parents = await sources(db, [*started, *candidates])
        direct = {group_key(t, parents, by_person=True) for t in started}
        copied = {group_key(t, parents, by_person=False) for t in started if has_copies and await has_copies(t)}
        rows.extend(t for t in candidates if group_key(t, parents, by_person=True) in direct
                    or group_key(t, parents, by_person=False) in copied)
    return rows


async def sources(db: AsyncSession, todos: Iterable[Todo]) -> dict[int, Todo]:
    """三级记录的 kind 统一为 NOTICE，从原待办恢复事件类型与责任人。"""
    ids = list({t.parent_id for t in todos if is_upgrade(t)})
    out = {}
    for start in range(0, len(ids), 1000):
        rows = await db.scalars(select(Todo).where(Todo.id.in_(ids[start:start + 1000])))
        out.update((t.id, t) for t in rows)
    return out


def group_key(t: Todo, parents: dict[int, Todo], *, by_person: bool) -> tuple:
    key = (t.kind, t.ref_type, t.ref_id, t.level, t.is_notice)
    if not is_upgrade(t):
        # 普通提醒保留原来按待办分发、或有抄送时按事项去重的规则。
        return (t.id,) if by_person else key
    parent = parents.get(t.parent_id)
    if t.is_notice and parent is None:
        return (t.id,)
    # 每轮巡检由 add_todos_bulk 统一写入 created_at，重试仍使用原批次。
    return (*key, t.created_at, parent.kind if parent else t.kind, t.user_id if by_person else None)


def for_recipient(group: list[Todo], user_id: int, extra_ids: set[int]) -> list[Todo]:
    """抄送人覆盖整个事项，其他人只接收升给自己的部分。"""
    if not extra_ids or user_id in extra_ids or not is_upgrade(group[0]):
        return group
    return [t for t in group if t.user_id == user_id]


def merged_card(group: list[Todo], parents: dict[int, Todo], title: str, desc: str, prefix: str = "",
                *, summary: str | None = None) -> tuple[str, str]:
    if summary:
        title = f"{prefix}{summary}"[:60]
    if len(group) < 2 or not is_upgrade(group[0]):
        return title, desc
    ids = list(dict.fromkeys(t.parent_id for t in group))
    if len(ids) < 2:
        return title, desc
    first = group[0]
    if first.level == 2 and not summary:
        # 二级原标题带有首位责任人姓名，合并后改用原业务标题。
        original = first.title.partition("：")[2].removesuffix("【代理】")
        if original:
            title = f"{prefix}【二级】{original}"[:60]
    people = {parents[tid].user_id for tid in ids if tid in parents}
    head = f"本次合并 {len(ids)} 条同一事项的升级提醒"
    if people:
        head += f"，涉及 {len(people)} 位责任人"
    if not summary:
        refs = "、".join(f"#{tid}" for tid in ids[:5])
        if len(ids) > 5:
            refs += f" 等 {len(ids)} 条"
        head += f"\n来源待办 {refs}"
    return title, f"{head}\n{desc}"[:250]


def folded_line(group: list[Todo], parents: dict[int, Todo], *, summary: str | None = None) -> str:
    title, _ = merged_card(group, parents, group[0].title, "", summary=summary)
    count = len({t.parent_id for t in group}) if is_upgrade(group[0]) else 0
    return f"合并 {count} 条 · {title[:36]}" if count > 1 else title[:36]

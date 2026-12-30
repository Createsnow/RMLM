"""轻量领域事件钩子：让平台底座与业务模块单向解耦，避免循环引用与反向依赖。"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
import inspect
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from ..db.models import DocRecon, Todo, User

_todo_hooks: list[Callable[[AsyncSession, Todo], Awaitable[None] | None]] = []
_todo_batch_hooks: list[Callable[[AsyncSession, list[Todo]], Awaitable[None] | None]] = []
_todo_bulk_preparers: list[Callable[[AsyncSession, list[dict]], Awaitable[bool] | bool]] = []
_todo_closed_hooks: list[Callable[[AsyncSession, list[int]], Awaitable[None] | None]] = []
_todo_deleted_hooks: list[Callable[[AsyncSession, list[Todo]], Awaitable[None] | None]] = []
_assignment_hooks: list[Callable[[AsyncSession], Awaitable[None] | None]] = []
_approval_reminder_check: Callable[[AsyncSession, list[Todo]], Awaitable[None]] | None = None
_line_changed_hooks: list[Callable[[AsyncSession, object], Awaitable[None] | None]] = []
_reversal_decided_hooks: list[Callable[[AsyncSession], Awaitable[None] | None]] = []
_recon_refresh_hooks: list[Callable[[AsyncSession], Awaitable[None] | None]] = []
_recon_view_filter: Callable[[AsyncSession, list[DocRecon]], Awaitable[Callable[[User, int], bool]]] | None = None
_event_alloc_cleaner: Callable[[AsyncSession, list[int]], Awaitable[int] | int] | None = None
_req_lines_cleaner: Callable[[AsyncSession, int], Awaitable[dict] | dict] | None = None
_req_line_deleted_hooks: list[Callable[[AsyncSession, int | None, User, list[str], str], Awaitable[None] | None]] = []
_offboard_checker: Callable[[AsyncSession, int], Awaitable[dict[str, list]] | dict[str, list]] | None = None
_offboard_formatter: Callable[[dict], str] | None = None
_clearance_reporter: Callable[[AsyncSession, int], Awaitable[dict] | dict] | None = None


async def _maybe_await(val):
    if inspect.isawaitable(val):
        return await val
    return val


def register_todo_hook(fn: Callable[[AsyncSession, Todo], Awaitable[None] | None]) -> None:
    """注册待办创建后的扩展钩子（例如企微消息排队 / 收集企微原生待办）。"""
    if fn not in _todo_hooks:
        _todo_hooks.append(fn)


async def emit_todo_created(db: AsyncSession, todo: Todo) -> None:
    for fn in _todo_hooks:
        await _maybe_await(fn(db, todo))


def register_todo_batch_hook(fn: Callable[[AsyncSession, list[Todo]], Awaitable[None] | None]) -> None:
    """注册批量待办创建后的扩展钩子（批量预加载策略与用户，避免大批量创建时 N+1 查库）。"""
    if fn not in _todo_batch_hooks:
        _todo_batch_hooks.append(fn)


async def emit_todos_created(db: AsyncSession, todos: list[Todo]) -> None:
    if not todos:
        return
    if _todo_batch_hooks:
        for fn in _todo_batch_hooks:
            await _maybe_await(fn(db, todos))
        return
    for t in todos:
        await emit_todo_created(db, t)


def register_todo_bulk_preparer(fn: Callable[[AsyncSession, list[dict]], Awaitable[bool] | bool]) -> None:
    """注册批量创建待办前的预判定钩子：返回 True 表示需要入库后获取 Todo.id 再触发 post-insert 钩子。"""
    if fn not in _todo_bulk_preparers:
        _todo_bulk_preparers.append(fn)


async def prepare_todos_bulk(db: AsyncSession, rows: list[dict]) -> bool:
    if not rows:
        return False
    if not _todo_bulk_preparers:
        return bool(_todo_hooks or _todo_batch_hooks)
    needs_post = False
    for fn in _todo_bulk_preparers:
        if await _maybe_await(fn(db, rows)):
            needs_post = True
    return needs_post


def register_todo_closed_hook(fn: Callable[[AsyncSession, list[int]], Awaitable[None] | None]) -> None:
    """注册待办关闭后的扩展钩子（例如同步完成企业微信原生待办）。"""
    if fn not in _todo_closed_hooks:
        _todo_closed_hooks.append(fn)


async def emit_todos_closed(db: AsyncSession, todo_ids: list[int]) -> None:
    if not todo_ids:
        return
    for fn in _todo_closed_hooks:
        await _maybe_await(fn(db, todo_ids))


def register_assignment_hook(fn: Callable[[AsyncSession], Awaitable[None] | None]) -> None:
    """各业务域自行核对未结事项，平台不写业务表。"""
    if fn not in _assignment_hooks:
        _assignment_hooks.append(fn)


def register_approval_reminder_check(fn: Callable[[AsyncSession, list[Todo]], Awaitable[None]]) -> None:
    """由领料模块在推送前复核本批催办，避免平台自行复制审批规则。"""
    global _approval_reminder_check
    _approval_reminder_check = fn


async def check_approval_reminders(db: AsyncSession, reminders: list[Todo]) -> None:
    if _approval_reminder_check is None:
        # 未装配业务模块时保留待发记录，不能把未核验的申请信息发出去。
        raise RuntimeError("领料催办资格核对未注册")
    await _approval_reminder_check(db, reminders)


def manager_change_user_ids(db: AsyncSession) -> set[int]:
    """本批更换直属上级的人员。仅用于标注改派原因，不参与审核判权。"""
    return db.info.setdefault("manager_change_user_ids", set())


async def emit_assignment_changed(db: AsyncSession) -> None:
    """每批组织或授权变更完成后，在原事务内按最新状态重算责任。"""
    try:
        await db.flush()
        for fn in _assignment_hooks:
            await _maybe_await(fn(db))
            await db.flush()
    finally:
        db.info.pop("manager_change_user_ids", None)


def register_offboard_checker(
    checker: Callable[[AsyncSession, int], Awaitable[dict[str, list]] | dict[str, list]],
    formatter: Callable[[dict], str],
    reporter: Callable[[AsyncSession, int], Awaitable[dict] | dict] | None = None,
) -> None:
    """由 ledger 模块注册离职清零检查器，供 org 与 wecom 同步在不反向依赖 ledger 的前提下调用。"""
    global _offboard_checker, _offboard_formatter, _clearance_reporter
    _offboard_checker = checker
    _offboard_formatter = formatter
    if reporter is not None:
        _clearance_reporter = reporter


async def check_offboard_blockers(db: AsyncSession, user_id: int) -> dict[str, list]:
    if _offboard_checker is None:
        return {"lines": [], "transfers": [], "reqs": []}
    return await _maybe_await(_offboard_checker(db, user_id))


def format_offboard_blockers(blockers: dict) -> str:
    if _offboard_formatter is None:
        return ""
    return _offboard_formatter(blockers)


async def build_clearance_report(db: AsyncSession, user_id: int) -> dict:
    if _clearance_reporter is None:
        return {"lines": [], "transfers": [], "reqs": [], "text": ""}
    return await _maybe_await(_clearance_reporter(db, user_id))


def register_line_changed_hook(fn: Callable[[AsyncSession, object], Awaitable[None] | None]) -> None:
    """注册台账行动作完成后的清理钩子（例如关闭已办结的处置类待办）。"""
    if fn not in _line_changed_hooks:
        _line_changed_hooks.append(fn)


async def emit_line_changed(db: AsyncSession, line) -> None:
    for fn in _line_changed_hooks:
        await _maybe_await(fn(db, line))


def register_reversal_decided_hook(fn: Callable[[AsyncSession], Awaitable[None] | None]) -> None:
    """注册冲销复核完成后的对账触发钩子。"""
    if fn not in _reversal_decided_hooks:
        _reversal_decided_hooks.append(fn)


async def emit_reversal_decided(db: AsyncSession) -> None:
    for fn in _reversal_decided_hooks:
        await _maybe_await(fn(db))


def register_todo_deleted_hook(fn: Callable[[AsyncSession, list[Todo]], Awaitable[None] | None]) -> None:
    """注册待办物理删除前的扩展钩子（例如异步销项已绑定的企微原生待办）。"""
    if fn not in _todo_deleted_hooks:
        _todo_deleted_hooks.append(fn)


async def emit_todos_deleted(db: AsyncSession, todos: list[Todo]) -> None:
    if not todos:
        return
    for fn in _todo_deleted_hooks:
        await _maybe_await(fn(db, todos))


def register_recon_refresh_hook(fn: Callable[[AsyncSession], Awaitable[None] | None]) -> None:
    """注册单据对账刷新钩子（管理员删单/删行释放绑定与分摊后重算对账）。"""
    if fn not in _recon_refresh_hooks:
        _recon_refresh_hooks.append(fn)


async def emit_recon_refresh(db: AsyncSession) -> None:
    for fn in _recon_refresh_hooks:
        await _maybe_await(fn(db))


def register_recon_view_filter(
    fn: Callable[[AsyncSession, list[DocRecon]], Awaitable[Callable[[User, int], bool]]],
) -> None:
    """由对账模块提供和正式单据列表一致的批量可见性判定。"""
    global _recon_view_filter
    _recon_view_filter = fn


async def recon_view_filter(db: AsyncSession, records: list[DocRecon]) -> Callable[[User, int], bool]:
    """返回本批次的 (用户, 对账记录 ID) 判定函数。未装配时禁止下发单据内容。"""
    if not records or _recon_view_filter is None:
        return lambda _user, _record_id: False
    return await _recon_view_filter(db, records)


def register_event_alloc_cleaner(fn: Callable[[AsyncSession, list[int]], Awaitable[int] | int]) -> None:
    """由 disposal 模块注册退库分摊清理器，供 ledger 删除领用行/事件时在不违反表归属的前提下级联清理 doc_alloc。"""
    global _event_alloc_cleaner
    _event_alloc_cleaner = fn


async def cleanup_event_allocs(db: AsyncSession, event_ids: list[int]) -> int:
    if not event_ids or _event_alloc_cleaner is None:
        return 0
    return int(await _maybe_await(_event_alloc_cleaner(db, event_ids)) or 0)


def register_req_lines_cleaner(fn: Callable[[AsyncSession, int], Awaitable[dict] | dict]) -> None:
    """由 ledger 模块注册领料申请级联删行器，供 requisition 删除已开单申请时级联清理领用行、物料码、事件与分摊。"""
    global _req_lines_cleaner
    _req_lines_cleaner = fn


async def cleanup_req_lines(db: AsyncSession, req_id: int) -> dict:
    if _req_lines_cleaner is None:
        return {"deleted_lines": 0, "deleted_events": 0, "deleted_allocs": 0}
    return await _maybe_await(_req_lines_cleaner(db, req_id))


def register_req_line_deleted_hook(
    fn: Callable[[AsyncSession, int | None, User, list[str], str], Awaitable[None] | None],
) -> None:
    """由 requisition 模块注册领用行删除留痕钩子（管理员直接删行时向所属申请追加流转记录）。"""
    if fn not in _req_line_deleted_hooks:
        _req_line_deleted_hooks.append(fn)


async def emit_req_line_deleted(
    db: AsyncSession,
    req_id: int | None,
    op: User,
    line_codes: list[str],
    reason: str = "",
) -> None:
    if not req_id or not line_codes:
        return
    for fn in _req_line_deleted_hooks:
        await _maybe_await(fn(db, req_id, op, line_codes, reason))

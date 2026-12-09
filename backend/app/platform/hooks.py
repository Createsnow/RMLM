"""轻量领域事件钩子：让平台底座与业务模块单向解耦，避免循环引用与反向依赖。"""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..db.models import Todo, User

_todo_hooks: list[Callable[[Session, Todo], None]] = []
_todo_closed_hooks: list[Callable[[Session, list[int]], None]] = []
_manager_changed_hooks: list[Callable[[Session, User], None]] = []
_line_changed_hooks: list[Callable[[Session, object], None]] = []
_reversal_decided_hooks: list[Callable[[Session], None]] = []
_offboard_checker: Callable[[Session, int], dict[str, list]] | None = None
_offboard_formatter: Callable[[dict], str] | None = None
_clearance_reporter: Callable[[Session, int], dict] | None = None


def register_todo_hook(fn: Callable[[Session, Todo], None]) -> None:
    """注册待办创建后的扩展钩子（例如企微消息排队 / 收集企微原生待办）。"""
    if fn not in _todo_hooks:
        _todo_hooks.append(fn)


def emit_todo_created(db: Session, todo: Todo) -> None:
    for fn in _todo_hooks:
        fn(db, todo)


def register_todo_closed_hook(fn: Callable[[Session, list[int]], None]) -> None:
    """注册待办关闭后的扩展钩子（例如同步完成企业微信原生待办）。"""
    if fn not in _todo_closed_hooks:
        _todo_closed_hooks.append(fn)


def emit_todos_closed(db: Session, todo_ids: list[int]) -> None:
    if not todo_ids:
        return
    for fn in _todo_closed_hooks:
        fn(db, todo_ids)


def register_manager_changed_hook(fn: Callable[[Session, User], None]) -> None:
    """注册直属上级变更后的扩展钩子（例如待审续期/改归还日改派）。"""
    if fn not in _manager_changed_hooks:
        _manager_changed_hooks.append(fn)


def emit_manager_changed(db: Session, user: User) -> None:
    for fn in _manager_changed_hooks:
        fn(db, user)


def register_offboard_checker(
    checker: Callable[[Session, int], dict[str, list]],
    formatter: Callable[[dict], str],
    reporter: Callable[[Session, int], dict] | None = None,
) -> None:
    """由 ledger 模块注册离职清零检查器，供 org 与 wecom 同步在不反向依赖 ledger 的前提下调用。"""
    global _offboard_checker, _offboard_formatter, _clearance_reporter
    _offboard_checker = checker
    _offboard_formatter = formatter
    if reporter is not None:
        _clearance_reporter = reporter


def check_offboard_blockers(db: Session, user_id: int) -> dict[str, list]:
    if _offboard_checker is None:
        return {"lines": [], "transfers": [], "reqs": []}
    return _offboard_checker(db, user_id)


def format_offboard_blockers(blockers: dict) -> str:
    if _offboard_formatter is None:
        return ""
    return _offboard_formatter(blockers)


def build_clearance_report(db: Session, user_id: int) -> dict:
    if _clearance_reporter is None:
        return {"lines": [], "transfers": [], "reqs": [], "text": ""}
    return _clearance_reporter(db, user_id)


def register_line_changed_hook(fn: Callable[[Session, object], None]) -> None:
    """注册台账行动作完成后的清理钩子（例如关闭已办结的处置类待办）。"""
    if fn not in _line_changed_hooks:
        _line_changed_hooks.append(fn)


def emit_line_changed(db: Session, line) -> None:
    for fn in _line_changed_hooks:
        fn(db, line)


def register_reversal_decided_hook(fn: Callable[[Session], None]) -> None:
    """注册冲销复核完成后的对账触发钩子。"""
    if fn not in _reversal_decided_hooks:
        _reversal_decided_hooks.append(fn)


def emit_reversal_decided(db: Session) -> None:
    for fn in _reversal_decided_hooks:
        fn(db)

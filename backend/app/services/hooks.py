"""轻量领域事件钩子：让基础服务与外围适配层单向解耦，避免循环引用。"""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..models import Todo, User

_todo_hooks: list[Callable[[Session, Todo], None]] = []
_todo_closed_hooks: list[Callable[[Session, list[int]], None]] = []
_manager_changed_hooks: list[Callable[[Session, User], None]] = []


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

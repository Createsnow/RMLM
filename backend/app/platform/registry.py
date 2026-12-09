"""业务模块声明与统一装配器（借鉴 MTP 模块化单体装配模式）。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import APIRouter, FastAPI


@dataclass(frozen=True)
class ModuleSpec:
    """每个业务模块通过 module.py 导出的标准装配契约。"""
    name: str
    title: str
    routers: tuple[APIRouter, ...] = ()
    owned_tables: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    on_startup: Callable[[], None] | None = None
    metadata: dict[str, object] = field(default_factory=dict)


def register_modules(app: FastAPI, modules: tuple[ModuleSpec, ...]) -> list[str]:
    """按声明顺序将各模块路由挂载到 FastAPI 应用，返回已加载模块名列表。"""
    loaded: list[str] = []
    for spec in modules:
        for router in spec.routers:
            app.include_router(router)
        loaded.append(spec.name)
    return loaded


def run_module_startup_hooks(modules: tuple[ModuleSpec, ...]) -> None:
    """在应用 lifespan 启动阶段依次触发模块级初始化钩子（如注册领域回调）。"""
    for spec in modules:
        if spec.on_startup is not None:
            spec.on_startup()

"""MySQL 分布式命名锁辅助（多实例 / 多工作进程防并发冲突，异步版）。"""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@asynccontextmanager
async def try_mysql_lock(db: AsyncSession, name: str, timeout: int = 0) -> AsyncIterator[bool]:
    """尝试获取 MySQL 命名锁（非 MySQL 方言直接返回 True），退出上下文时自动释放。"""
    bind = db.bind
    if bind is None or bind.dialect.name != "mysql":
        yield True
        return
    got = (await db.execute(text("SELECT GET_LOCK(:name, :timeout)"), {"name": name, "timeout": timeout})).scalar()
    if got != 1:
        yield False
        return
    try:
        yield True
    finally:
        await db.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})

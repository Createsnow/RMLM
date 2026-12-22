"""MySQL 分布式命名锁辅助（多实例 / 多工作进程防并发冲突，异步版）。"""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


@asynccontextmanager
async def try_mysql_lock(db: AsyncSession, name: str, timeout: int = 0) -> AsyncIterator[bool]:
    """尝试获取 MySQL 命名锁（非 MySQL 方言直接返回 True），退出上下文时自动释放。

    MySQL 命名锁绑定在物理连接上；为支持调用方在持锁期间按步骤 commit/rollback（避免会话提交后
    底层连接归还连接池导致锁泄漏或释放错连接），在 MySQL 下使用独立连接持有与释放锁。
    """
    bind = db.bind
    if bind is None or bind.dialect.name != "mysql":
        yield True
        return
    # AsyncSession.bind 返回异步引擎。若误走会话连接，业务 commit 后可能在另一连接上解锁。
    if isinstance(bind, AsyncEngine):
        async with bind.connect() as lock_conn:
            try:
                got = (
                    await lock_conn.execute(text("SELECT GET_LOCK(:name, :timeout)"), {"name": name, "timeout": timeout})
                ).scalar()
                await lock_conn.commit()
            except BaseException:
                # 请求中断时服务端可能已经取得锁，销毁连接以免连同命名锁一起归池。
                await lock_conn.invalidate()
                raise
            if got != 1:
                yield False
                return
            try:
                yield True
            finally:
                try:
                    await lock_conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
                    await lock_conn.commit()
                except BaseException:
                    # 释放语句中断时不能让仍持锁的物理连接回到池中。
                    await lock_conn.invalidate()
                    raise
        return

    got = (await db.execute(text("SELECT GET_LOCK(:name, :timeout)"), {"name": name, "timeout": timeout})).scalar()
    if got != 1:
        yield False
        return
    try:
        yield True
    finally:
        await db.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})

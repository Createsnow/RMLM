"""MySQL 分布式命名锁辅助（多实例 / 多工作进程防并发冲突，异步版）。"""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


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
    from .. import db as dbmod

    if dbmod.engine.sync_engine is bind:
        async with dbmod.engine.connect() as lock_conn:
            got = (
                await lock_conn.execute(text("SELECT GET_LOCK(:name, :timeout)"), {"name": name, "timeout": timeout})
            ).scalar()
            await lock_conn.commit()
            if got != 1:
                yield False
                return
            try:
                yield True
            finally:
                try:
                    await lock_conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
                    await lock_conn.commit()
                except Exception:  # noqa: BLE001  连接已断时 MySQL 会自动释放会话级命名锁
                    pass
        return

    got = (await db.execute(text("SELECT GET_LOCK(:name, :timeout)"), {"name": name, "timeout": timeout})).scalar()
    if got != 1:
        yield False
        return
    try:
        yield True
    finally:
        await db.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})

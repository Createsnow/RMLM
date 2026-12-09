"""MySQL 分布式命名锁辅助（多实例 / 多工作进程防并发冲突）。"""
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session


@contextmanager
def try_mysql_lock(db: Session, name: str, timeout: int = 0) -> Iterator[bool]:
    """尝试获取 MySQL 命名锁（非 MySQL 方言直接返回 True），退出上下文时自动释放。"""
    if db.bind is None or db.bind.dialect.name != "mysql":
        yield True
        return
    got = db.execute(text("SELECT GET_LOCK(:name, :timeout)"), {"name": name, "timeout": timeout}).scalar()
    if got != 1:
        yield False
        return
    try:
        yield True
    finally:
        db.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})

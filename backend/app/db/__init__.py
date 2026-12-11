"""异步数据库连接池（SQLAlchemy 2.0 AsyncEngine + asyncmy）、事务依赖与 ORM 声明基类。"""
from collections.abc import AsyncIterator, Awaitable, Callable
import inspect

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from ..core.config import settings, to_async_database_url


class Base(DeclarativeBase):
    pass


_before_commit_hooks: list[Callable[[AsyncSession], Awaitable[None] | None]] = []
_after_commit_hooks: list[Callable[[AsyncSession], Awaitable[None] | None]] = []
_after_rollback_hooks: list[Callable[[AsyncSession], Awaitable[None] | None]] = []


def register_session_hooks(
    *,
    before_commit: Callable[[AsyncSession], Awaitable[None] | None] | None = None,
    after_commit: Callable[[AsyncSession], Awaitable[None] | None] | None = None,
    after_rollback: Callable[[AsyncSession], Awaitable[None] | None] | None = None,
) -> None:
    """注册异步会话提交/回滚钩子（用于企微待办分流与提交后异步推送）。"""
    if before_commit is not None and before_commit not in _before_commit_hooks:
        _before_commit_hooks.append(before_commit)
    if after_commit is not None and after_commit not in _after_commit_hooks:
        _after_commit_hooks.append(after_commit)
    if after_rollback is not None and after_rollback not in _after_rollback_hooks:
        _after_rollback_hooks.append(after_rollback)


class RmlmAsyncSession(AsyncSession):
    """支持原生 async before_commit / after_commit / after_rollback 钩子的异步会话。"""

    async def commit(self) -> None:
        for fn in list(_before_commit_hooks):
            res = fn(self)
            if inspect.isawaitable(res):
                await res
        await super().commit()
        for fn in list(_after_commit_hooks):
            res = fn(self)
            if inspect.isawaitable(res):
                await res

    async def rollback(self) -> None:
        await super().rollback()
        for fn in list(_after_rollback_hooks):
            res = fn(self)
            if inspect.isawaitable(res):
                await res


def _build_engine(url: str) -> AsyncEngine:
    async_url = to_async_database_url(url)
    kwargs: dict = {"future": True}
    if async_url.startswith("sqlite") or settings.db_null_pool:
        kwargs["poolclass"] = NullPool
    else:
        kwargs.update(
            pool_pre_ping=True,
            pool_recycle=settings.db_pool_recycle,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
        )
    return create_async_engine(async_url, **kwargs)


engine: AsyncEngine = _build_engine(settings.database_url)
SessionLocal = async_sessionmaker(bind=engine, class_=RmlmAsyncSession, autoflush=False, expire_on_commit=False)


def rebind(url: str) -> AsyncEngine:
    """测试或工具脚本切换异步数据库连接。"""
    global engine
    engine = _build_engine(url)
    SessionLocal.configure(bind=engine)
    return engine


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as db:
        try:
            yield db
            await db.commit()
        except Exception:
            await db.rollback()
            raise

"""进程内异步定时任务调度器（运行在 asyncio 事件循环上，不依赖 Redis）。

启动后短暂延迟（默认 30 秒）执行首次 tick，之后每 15 分钟执行一次；多 worker 进程下由 MySQL 命名锁防重。
停机时取消后台任务，未提交事务由 MySQL 回滚，命名锁随连接断开释放。
"""
import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from .. import db as dbmod

log = logging.getLogger("rmlm.scheduler")
INITIAL_DELAY_SECONDS = 30
INTERVAL_SECONDS = 15 * 60
_task: asyncio.Task | None = None
_stop_event: asyncio.Event | None = None
_tick_fn: Callable[[AsyncSession], Awaitable[dict | None]] | None = None


def _tick_summary(result: dict) -> dict:
    """保留巡检统计，账号变更、离职明细和待办收件人仅供管理员在同步记录查看。"""
    daily = result.get("daily")
    contacts = daily.get("contact_sync") if isinstance(daily, dict) else None
    if not isinstance(contacts, dict):
        return result
    details = {"changes", "offboard_details", "out_of_scope", "invalid_members", "directory_error"}
    summary = {k: v for k, v in contacts.items() if k not in details}
    return {**result, "daily": {**daily, "contact_sync": summary}}


async def _run() -> None:
    if _tick_fn is None:
        return
    async with dbmod.SessionLocal() as db:
        try:
            res = await _tick_fn(db)
            await db.commit()
            if res:
                log.info("tick %s", _tick_summary(res))
        except asyncio.CancelledError:
            await db.rollback()
            raise
        except Exception:
            await db.rollback()
            log.exception("tick failed")


async def _loop() -> None:
    assert _stop_event is not None
    wait_seconds = INITIAL_DELAY_SECONDS
    while True:
        try:
            await asyncio.wait_for(_stop_event.wait(), timeout=wait_seconds)
            return
        except TimeoutError:
            await _run()
            wait_seconds = INTERVAL_SECONDS


def start(tick_fn: Callable[[AsyncSession], Awaitable[dict | None]]) -> None:
    global _task, _stop_event, _tick_fn
    _tick_fn = tick_fn
    if _task and not _task.done():
        return
    _stop_event = asyncio.Event()
    _task = asyncio.create_task(_loop(), name="rmlm-scheduler")


async def stop() -> None:
    """停止调度；正在执行的 tick 立即取消并清理连接。"""
    global _task, _stop_event
    if _stop_event is not None:
        _stop_event.set()
    task = _task
    _task = None
    _stop_event = None
    if task is not None and not task.done():
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

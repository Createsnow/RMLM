"""进程内定时任务调度器（不依赖 Redis）。每 15 分钟执行一次 tick（启动 15 分钟后第一次）。

跑在守护线程里：停服务时不等正在执行的 tick（如金蝶同步），进程可以马上退出；
没提交的事务由 MySQL 回滚，命名锁随连接断开释放，下一次 tick 会重新处理。
"""
from collections.abc import Callable
import logging
import threading

from sqlalchemy.orm import Session

from .. import db as dbmod

log = logging.getLogger("rmlm.scheduler")
INTERVAL_SECONDS = 15 * 60
_stop = threading.Event()
_thread: threading.Thread | None = None
_tick_fn: Callable[[Session], dict | None] | None = None


def _run() -> None:
    if _tick_fn is None:
        return
    with dbmod.SessionLocal() as db:
        try:
            res = _tick_fn(db)
            db.commit()
            if res:
                log.info("tick %s", res)
        except Exception:
            db.rollback()
            log.exception("tick failed")


def _loop() -> None:
    while not _stop.wait(INTERVAL_SECONDS):
        _run()


def start(tick_fn: Callable[[Session], dict | None]) -> None:
    global _thread, _tick_fn
    _tick_fn = tick_fn
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="rmlm-scheduler", daemon=True)
    _thread.start()


def stop() -> None:
    """停止调度；正在执行的 tick 不等它结束。"""
    global _thread
    _stop.set()
    _thread = None

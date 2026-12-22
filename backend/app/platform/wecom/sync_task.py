"""手动与定时同步共用的事务、运行状态与失败提醒。"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from ...core import clock
from ...core.errors import BizError
from ..common import add_todo, close_todos_bulk, kv_get, kv_set, save_job, users_with_role
from ..locks import try_mysql_lock
from .availability import mark_incomplete
from .constants import JOB, WeComError

log = logging.getLogger("rmlm.wecom")
_local_lock = asyncio.Lock()
_BUSY = "企业微信通讯录正在同步中，请等待本次同步完成"


async def _record(
    db: AsyncSession, result: dict, task: str, error: str = "", *, dept_ids: list[int] | None = None,
) -> None:
    now = clock.now()
    stamp = now.isoformat(sep=" ", timespec="seconds")
    times = await kv_get(db, "wecom_sync_times") or {}
    mode = result.get("mode", task)
    times.update(attempt_at=stamp, mode=mode)
    failures = times.setdefault("failures", {})
    if not error:
        # 单节点读取失败时没有核对任何人，保留上次真实核对时间与明细。
        incomplete = result.get("directory_incomplete")
        if mode != "depts_only" and not (incomplete and mode == "partial"):
            times.update(checked_at=stamp, checked_mode=mode)
            await save_job(db, JOB, last_run_at=now, last_result=json.dumps(result, ensure_ascii=False))
        if incomplete:
            error = result["directory_error"]
        elif result.get("scope_empty"):
            error = "应用可见范围为空，请先确认企微授权"
        else:
            if mode in ("full", "partial"):
                times.update(directory_at=stamp, directory_mode=mode)
            if mode in ("full", "partial", "depts_only") or result.get("needs_scope_selection"):
                times["tree_at"] = stamp
            # 只消除本次实际覆盖的故障。不同部门不能互相销警。
            failures.pop(mode, None)
            if mode == "full":
                failures.pop("bound_only", None)
            covered = set(result.get("synced_depts", []))
            for key, fault in list(failures.items()):
                if not fault.get("dept_ids"):
                    continue
                # 仅刷新父节点不能解除尚未恢复的子部门告警。
                fault["dept_ids"] = sorted(set(fault["dept_ids"]) - covered)
                if not fault["dept_ids"]:
                    failures.pop(key)
            if result.get("invalid_members"):
                error = "部分企微账号返回的身份或状态不完整，请核对后重试"
            else:
                times["success_at"] = stamp
    if error:
        fault = {"at": stamp, "error": error, "mode": task}
        key = task
        if dept_ids:
            key += ":" + ",".join(map(str, sorted(set(dept_ids))))
            previous = failures.get(key, {}).get("dept_ids", [])
            fault["dept_ids"] = sorted(set(previous).union(result.get("incomplete_depts") or dept_ids))
        failures[key] = fault
        for admin in await users_with_role(db, "ADMIN"):
            await add_todo(db, admin.id, "SYNC_FAIL", f"企微通讯录同步异常：{error}"[:230],
                           "wecom_sync", 0, dedupe=True)
    elif not failures:
        await close_todos_bulk(db, "wecom_sync", [0], ("SYNC_FAIL",), include_legacy_sync=mode == "full")
    await kv_set(db, "wecom_sync_times", times)


async def execute_sync(
    db: AsyncSession, task: str, operation: Callable[[], Awaitable[dict]], *, daily: bool = False,
    dept_ids: list[int] | None = None, children: bool = True,
) -> dict:
    """同步入口持锁到业务数据和任务结果一起提交。失败先回滚业务写入再保存故障状态。"""
    if _local_lock.locked():
        raise BizError(_BUSY, 409)
    async with _local_lock, try_mysql_lock(db, "rmlm_wecom_contacts", 0) as acquired:
        if not acquired:
            raise BizError(_BUSY, 409)
        nested = db.in_nested_transaction()
        try:
            async with db.begin_nested():
                result = await operation()
                await _record(db, result, task, dept_ids=dept_ids)
            if not nested:
                await db.commit()
            return result
        except BizError:
            if not nested:
                await db.rollback()
            raise
        except asyncio.CancelledError:
            if not nested:
                await db.rollback()
            raise
        except Exception as exc:
            if not nested:
                await db.rollback()
            log.error("wecom %s sync failed: %s (code %s)", task, type(exc).__name__, getattr(exc, "code", None))
            # 异常中可能含带查询参数的上游 URL，不原样写入前端可见的任务状态。
            message = "同步失败，请检查企微配置与运行日志"
            if isinstance(exc, WeComError) and exc.code:
                message = f"企微接口返回错误 {exc.code}，请检查应用权限与配置"
            # 目录异常后若后续逐人核对也失败，回滚已撤销原失效标记，这里必须重建。
            affected = []
            if task in ("full", "partial"):
                affected = await mark_incomplete(db, dept_ids, children, message)
            await _record(db, {"incomplete_depts": affected}, task, message, dept_ids=dept_ids)
            if not nested:
                await db.commit()
            if daily:
                return {"error": message}
            if isinstance(exc, WeComError):
                raise BizError(message, 502) from exc
            raise

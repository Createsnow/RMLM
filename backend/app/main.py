"""研发物料管家 RMLM 应用装配入口。"""
from contextlib import asynccontextmanager
import logging
import os
import threading
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db as dbmod
from .api.health import router as health_router
from .core import scheduler
from .core.config import check_jwt_secret, settings
from .db.schema import ensure_schema_async, mysql_schema_lock_async
from .db.seed import seed_initial_data
from .middleware import audit_middleware, request_id_middleware
from .modules import ALL_MODULES
from .modules.ledger import api as ledger
from .modules.ops.services import jobs
from .platform.common import kv_get, kv_set
from .platform.registry import register_modules, run_module_startup_hooks
from .platform.wecom import install_push_hook, install_request_todo_hook

log = logging.getLogger("rmlm")

EXIT_GRACE_SECONDS = 5
_watchdog: threading.Thread | None = None


async def init_db() -> None:
    """启动时持 MySQL 命名锁自动建缺失表并严格校验已存在表结构（单一建表源 V1__init.sql，无外键、无 ALTER 补列），
    随后在同一锁内初始化种子数据，避免多 worker 并发启动竞态，最后确保模块钩子已注册。
    """
    async with mysql_schema_lock_async(dbmod.engine):
        await ensure_schema_async(dbmod.engine, hold_lock=False)
        await seed_initial_data()
        # 与建表共用启动锁，避免多个 worker 重复给存量冲销派单。
        async with dbmod.SessionLocal() as db:
            if not await kv_get(db, "migrated_reversal_close_perm_v1"):
                await ledger.sync_reversal_reviews(db)
                await kv_set(db, "migrated_reversal_close_perm_v1", True)
                await db.commit()
    run_module_startup_hooks(ALL_MODULES)


def arm_exit_watchdog(grace: float = EXIT_GRACE_SECONDS) -> None:
    """服务停止后兜底：主线程结束时若还有请求线程未结束，最多再等 grace 秒后退出。"""
    def watch() -> None:
        threading.main_thread().join()
        time.sleep(grace)
        log.warning("仍有后台任务未结束，已强制退出")
        logging.shutdown()
        os._exit(0)

    global _watchdog
    if _watchdog is None:
        _watchdog = threading.Thread(target=watch, name="rmlm-exit-watchdog", daemon=True)
        _watchdog.start()


@asynccontextmanager
async def lifespan(_app):
    check_jwt_secret(settings.jwt_secret)
    install_request_todo_hook()
    if settings.wecom_enabled:
        install_push_hook()
    await init_db()
    if settings.enable_scheduler:
        scheduler.start(jobs.tick_locked)
    yield
    if settings.enable_scheduler:
        await scheduler.stop()
    await dbmod.engine.dispose()
    arm_exit_watchdog()


app = FastAPI(title="研发物料管家 RMLM", version="1.0.0", lifespan=lifespan)
app.middleware("http")(audit_middleware)
app.middleware("http")(request_id_middleware)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.include_router(health_router)
LOADED_MODULES = register_modules(app, ALL_MODULES)
run_module_startup_hooks(ALL_MODULES)

FIELD_LABELS = {
    "project_id": "项目",
    "customer_code": "客户代码",
    "material_id": "物料",
    "reason_code": "领料原因",
    "remark": "领料原因明细备注",
    "expected_return": "预计归还日",
    "long_cycle_months": "长周期月数",
    "qty": "数量",
    "agent_id": "代理人",
    "start_at": "开始时间",
    "end_at": "结束时间",
    "to_user_id": "受让人",
    "location_id": "库位 / 工位",
    "new_date": "新归还日",
    "months": "续期月数",
    "username": "账号",
    "name": "名称",
    "code": "编码",
}


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    errs = exc.errors()
    if errs:
        e = errs[0]
        loc = [str(x) for x in e.get("loc", ()) if x not in ("body", "query", "path")]
        field = next((part for part in reversed(loc) if not part.isdigit()), "")
        label = FIELD_LABELS.get(field, field)
        etype = e.get("type", "")
        inp = e.get("input")
        if etype == "missing" or inp is None or inp == "":
            msg = f"请填写或选择{label}" if label else "请填写完整的必填项"
        elif "int" in etype or "float" in etype or "decimal" in etype:
            msg = f"{label}格式不正确（应为数字）" if label else "数字格式不正确"
        elif "date" in etype or "time" in etype:
            msg = f"{label}格式不正确" if label else "日期或时间格式不正确"
        else:
            msg = f"{label}格式不正确" if label else "提交的参数格式不正确"
        return JSONResponse({"detail": msg}, status_code=422)
    return JSONResponse({"detail": "提交的参数格式不正确"}, status_code=422)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error")
    return JSONResponse({"detail": "系统内部错误，请联系管理员"}, status_code=500)


# 前端（构建产物）
class _ImmutableStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        return resp


if settings.static_dir.exists():
    app.mount("/assets", _ImmutableStaticFiles(directory=settings.static_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        f = settings.static_dir / path
        if path and f.is_file() and settings.static_dir in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(settings.static_dir / "index.html", headers={"Cache-Control": "no-cache"})

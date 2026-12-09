import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager

import jwt
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import String, UniqueConstraint, inspect, select, text
from sqlalchemy.schema import CreateColumn

from . import db as dbmod
from .api import biz, core
from .config import check_jwt_secret, settings
from .dicts import SEED
from .models import AuditLog, DictItem, SysSetting, User
from .security import RENEW_HEADER, hash_password
from .services.wecom import WECOM_TODOS_HEADER, begin_request_todos, end_request_todos, install_push_hook, install_request_todo_hook

log = logging.getLogger("rmlm")


def upgrade_schema() -> None:
    """轻量升级：给已有表补上新增的列和索引；字符串列只加长不缩短；
    模型里已不再唯一的单列唯一索引（先建好普通索引）去掉唯一约束。不删列、不改其他类型。"""
    insp = inspect(dbmod.engine)
    existing = set(insp.get_table_names())
    with dbmod.engine.begin() as conn:
        for table in dbmod.Base.metadata.sorted_tables:
            if table.name not in existing:
                continue
            cols = {c["name"]: c for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in cols:
                    ddl = CreateColumn(col).compile(dialect=dbmod.engine.dialect)
                    conn.execute(text(f"ALTER TABLE `{table.name}` ADD COLUMN {ddl}"))
                    log.info("schema: %s.%s added", table.name, col.name)
                    continue
                want, have_len = getattr(col.type, "length", None), getattr(cols[col.name]["type"], "length", None)
                if isinstance(col.type, String) and want and have_len and have_len < want:
                    null = "NULL" if col.nullable else "NOT NULL"
                    conn.execute(text(f"ALTER TABLE `{table.name}` MODIFY `{col.name}` VARCHAR({want}) {null}"))
                    log.info("schema: %s.%s widened to %s", table.name, col.name, want)
            have_idx = {i["name"] for i in insp.get_indexes(table.name)}
            for idx in table.indexes:
                if idx.name not in have_idx:
                    idx.create(conn)
                    log.info("schema: index %s added", idx.name)
            model_unique = {c.name for c in table.columns if c.unique} | {
                i.columns.keys()[0] for i in table.indexes if i.unique and len(i.columns) == 1}
            for cons in table.constraints:
                if isinstance(cons, UniqueConstraint) and len(cons.columns) == 1:
                    model_unique.add(cons.columns.keys()[0])
            for i in insp.get_indexes(table.name):
                cols_ = i["column_names"]
                if i.get("unique") and len(cols_) == 1 and cols_[0] not in model_unique and table.c.get(cols_[0]) is not None:
                    conn.execute(text(f"ALTER TABLE `{table.name}` DROP INDEX `{i['name']}`"))
                    log.info("schema: unique index %s.%s dropped", table.name, i["name"])


def init_db() -> None:
    dbmod.Base.metadata.create_all(dbmod.engine)
    upgrade_schema()
    with dbmod.SessionLocal() as db:
        for dtype, items in SEED.items():
            have = set(db.scalars(select(DictItem.code).where(DictItem.dict_type == dtype)))
            for i, (code, name, meaning) in enumerate(items):
                if code not in have:
                    db.add(DictItem(dict_type=dtype, code=code, name=name, meaning=meaning or None, sort=i))
        if not db.scalar(select(User.id).limit(1)):
            db.add(User(username=settings.admin_username, name="系统管理员", roles="ADMIN,USER",
                        password_hash=hash_password(settings.admin_password)))
        if not db.get(SysSetting, "migrated_role_split_recon_v1"):
            for u in db.scalars(select(User).where(User.roles.like("%KEEPER%"))):
                if "KEEPER" in u.role_set and "RECON" not in u.role_set:
                    u.roles = ",".join(sorted(u.role_set | {"RECON"}))
            db.add(SysSetting(key="migrated_role_split_recon_v1", value="1"))
        if not db.get(SysSetting, "migrated_role_merge_warehouse_v1"):
            for u in db.scalars(select(User).where(User.roles.like("%WAREHOUSE%"))):
                if "WAREHOUSE" in u.role_set:
                    u.roles = ",".join(sorted((u.role_set - {"WAREHOUSE"}) | {"KEEPER"}))
            db.add(SysSetting(key="migrated_role_merge_warehouse_v1", value="1"))
        if not db.get(SysSetting, "migrated_role_simplify_manager_v1"):
            legacy_mgr = {"DEPT_HEAD", "VP"}
            legacy_all = legacy_mgr | {"PROJECT_VIEW"}
            for u in db.scalars(select(User)):
                if u.role_set & legacy_all:
                    roles = u.role_set - legacy_all
                    if u.role_set & legacy_mgr:
                        roles.add("MANAGER")
                    roles.add("USER")
                    u.roles = ",".join(sorted(roles))
            db.add(SysSetting(key="migrated_role_simplify_manager_v1", value="1"))
        db.commit()


EXIT_GRACE_SECONDS = 5
_watchdog: threading.Thread | None = None


def arm_exit_watchdog(grace: float = EXIT_GRACE_SECONDS) -> None:
    """服务停止后兜底：主线程结束时若还有请求线程没跑完（例如停服务时正在手动同步金蝶，
    请求已被 uvicorn 取消但线程还在跑），Python 会一直等它，进程关不掉。
    这里最多再等 grace 秒就直接结束进程；没提交的事务由 MySQL 回滚。"""
    def watch() -> None:
        threading.main_thread().join()
        time.sleep(grace)
        log.warning("仍有后台任务未结束，已强制退出")
        logging.shutdown()
        os._exit(0)

    global _watchdog
    if _watchdog is None:  # 测试里每个用例都会走一遍 lifespan，只需一个
        _watchdog = threading.Thread(target=watch, name="rmlm-exit-watchdog", daemon=True)
        _watchdog.start()


@asynccontextmanager
async def lifespan(_app):
    check_jwt_secret(settings.jwt_secret)
    init_db()
    install_request_todo_hook()
    if settings.wecom_enabled:
        install_push_hook()
    if settings.enable_scheduler:
        from .scheduler import start

        start()
    yield
    if settings.enable_scheduler:
        from .scheduler import stop

        stop()
    dbmod.engine.dispose()
    arm_exit_watchdog()


app = FastAPI(title="研发物料管家 RMLM", version="1.0.0", lifespan=lifespan)
app.include_router(core.router)
app.include_router(biz.router)

SENSITIVE = {"password", "old", "new", "code"}


@app.middleware("http")
async def audit(request: Request, call_next):
    body_text = None
    if request.method in ("POST", "PUT", "DELETE", "PATCH") and request.url.path.startswith("/api/"):
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("application/json"):
            raw = await request.body()
            try:
                data = json.loads(raw or b"{}")
                if isinstance(data, dict):
                    data = {k: ("***" if k in SENSITIVE else v) for k, v in data.items()}
                body_text = json.dumps(data, ensure_ascii=False)[:4000]
            except ValueError:
                body_text = raw[:4000].decode(errors="replace")
        elif ctype.startswith("multipart/"):
            body_text = "(文件上传)"
    ua = (request.headers.get("user-agent") or "").lower()
    in_wecom = "wxwork" in ua or request.headers.get("x-wecom-client") == "1"
    todo_bucket, todo_tok = begin_request_todos(in_wecom=in_wecom)
    try:
        response = await call_next(request)
    finally:
        end_request_todos(todo_tok)
    if todo_bucket and response.status_code < 400:
        response.headers[WECOM_TODOS_HEADER] = ",".join(str(i) for i in dict.fromkeys(todo_bucket))
    # 登录凭证滑动续期（见 security.current_user）：文件下载等直接返回 Response 的接口也能带上
    new_token = getattr(request.state, "new_token", None)
    if new_token:
        response.headers[RENEW_HEADER] = new_token
    if request.method in ("POST", "PUT", "DELETE", "PATCH") and request.url.path.startswith("/api/"):
        uid = None
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            try:
                uid = int(jwt.decode(auth[7:], settings.jwt_secret, algorithms=["HS256"])["sub"])
            except Exception:
                uid = None
        try:
            with dbmod.SessionLocal() as db:
                db.add(AuditLog(user_id=uid, method=request.method, path=str(request.url.path)[:255],
                                status=response.status_code, body=body_text,
                                ip=request.client.host if request.client else None))
                db.commit()
        except Exception:  # 审计失败不影响业务
            log.exception("audit log failed")
    return response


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


@app.get("/api/health")
def health():
    return {"ok": True}


# 容器健康检查（Docker HEALTHCHECK / compose healthcheck）：live 只看进程活着；ready 还要能连上数据库，
# web 容器等 api 就绪后才启动
@app.get("/health/live", include_in_schema=False)
def health_live():
    return {"status": "UP"}


@app.get("/health/ready", include_in_schema=False)
def health_ready():
    try:
        with dbmod.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        log.warning("health/ready: 数据库连接失败", exc_info=True)
        return JSONResponse({"status": "DOWN", "db": "DOWN"}, status_code=503)
    return {"status": "UP", "db": "UP"}


# 前端（构建产物）
if settings.static_dir.exists():
    app.mount("/assets", StaticFiles(directory=settings.static_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = settings.static_dir / path
        if path and f.is_file() and settings.static_dir in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(settings.static_dir / "index.html")

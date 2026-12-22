"""主数据同步：从金蝶只读拉取物料档案，写入中台物料表。

规则：
- 按编码对齐：有则更新名称、规格、单位、分组，没有则新建；
- 金蝶禁用的物料在中台置为停用：保留历史领用行的引用，但不能再申请；
- 单价不从物料档案取（金蝶物料档案基本不维护单价），金额以 ERP 单据行单价为准；
- 增量：按金蝶"修改日期"，水位记在 sys_setting（job:k3_material），下次从水位往前回退 10 分钟再拉，避免漏单。
"""
from __future__ import annotations

import inspect
import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ....core import clock
from ....core.config import settings
from ....core.errors import BizError
from ....db.models import Material
from ....platform.common import JobState, add_todo, close_todos_bulk, get_job, kv_set, put_job, users_with_role

log = logging.getLogger("rmlm.sync")

JOB = "k3_material"
OVERLAP = timedelta(minutes=10)
UPSERT_BATCH = 1000


async def _maybe(val):
    return await val if inspect.isawaitable(val) else val


def make_reader():
    """返回金蝶读取器；没有配置金蝶接口时报错。测试里可替换此函数。"""
    if not settings.k3_enabled:
        raise BizError("未配置金蝶接口（K3_SERVER_URL 等环境变量），请先用 Excel 导入物料")
    from ....platform.k3cloud import K3CloudReader

    return K3CloudReader()


def _cut(v: str | None, n: int) -> str | None:
    return v[:n] if v else v


async def _job(db: AsyncSession) -> JobState:
    return await get_job(db, JOB) or JobState(name=JOB)


async def status(db: AsyncSession) -> dict:
    jr = await get_job(db, JOB)
    return {
        "configured": settings.k3_enabled,
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
        "watermark": jr.last_key if jr else None,
        "last_result": json.loads(jr.last_result) if jr and jr.last_result else None,
    }


def _dialect_name(db: AsyncSession) -> str:
    bind = db.bind
    return bind.dialect.name if bind is not None else ""


def _upsert_insert_stmt(dialect: str, rows: list[dict]):
    if dialect == "mysql":
        stmt = mysql_insert(Material).values(rows)
        return stmt.on_duplicate_key_update(
            name=stmt.inserted.name,
            spec=stmt.inserted.spec,
            unit=stmt.inserted.unit,
            category=stmt.inserted.category,
            erp_id=func.coalesce(stmt.inserted.erp_id, Material.erp_id),
            active=stmt.inserted.active,
            synced_at=stmt.inserted.synced_at,
            updated_at=stmt.inserted.updated_at,
        )
    if dialect == "sqlite":
        stmt = sqlite_insert(Material).values(rows)
        return stmt.on_conflict_do_update(
            index_elements=[Material.code],
            set_={
                "name": stmt.excluded.name,
                "spec": stmt.excluded.spec,
                "unit": stmt.excluded.unit,
                "category": stmt.excluded.category,
                "erp_id": func.coalesce(stmt.excluded.erp_id, Material.erp_id),
                "active": stmt.excluded.active,
                "synced_at": stmt.excluded.synced_at,
                "updated_at": stmt.excluded.updated_at,
            },
        )
    return insert(Material).values(rows)


async def apply_materials(
    db: AsyncSession,
    rows: list[dict],
    *,
    include_forbidden: bool = False,
    batch_size: int = UPSERT_BATCH,
) -> dict:
    """把金蝶物料行分批写入中台物料表，返回统计。

    - 分批查询（每批 1000 条）+ 批量 UPSERT / 批量按主键更新，避免 20 万+ 编码拼成超大 IN 语句和 ORM 逐行写入；
    - 新建批次使用 ON DUPLICATE KEY UPDATE / ON CONFLICT DO UPDATE，避免与并发单据补料产生唯一键冲突回滚；
    - include_forbidden=True 用于单据同步按编码自动补齐：历史单据引用到的已禁用物料也一并建入并置停用，
      既不阻塞历史单据入库与对账，又阻止新建申请继续选用。"""
    stats = {"fetched": len(rows), "created": 0, "updated": 0, "disabled": 0, "enabled": 0}
    if not rows:
        return stats
    now = clock.now()
    dialect = _dialect_name(db)
    case_insensitive = dialect == "mysql"

    def _norm_key(c: str) -> str:
        return c.casefold() if case_insensitive else c

    by_key: dict[str, dict] = {}
    for r in rows:  # 同一编码多行时以最后修改的为准（MySQL 大小写不敏感索引同步按 casefold 去重）
        code = (r.get("code") or "").strip()
        if not code:
            continue
        k = _norm_key(code)
        prev = by_key.get(k)
        if prev is None or (r.get("modified_at") or datetime.min) >= (prev.get("modified_at") or datetime.min):
            by_key[k] = {**r, "code": code}

    items = list(by_key.values())
    step = max(1, int(batch_size or UPSERT_BATCH))
    had_updates = False
    for i in range(0, len(items), step):
        chunk = items[i:i + step]
        chunk_codes = [r["code"] for r in chunk]
        existing_rows = (
            await db.execute(
                select(
                    Material.id,
                    Material.code,
                    Material.name,
                    Material.unit,
                    Material.erp_id,
                    Material.active,
                ).where(Material.code.in_(chunk_codes))
            )
        ).all()
        existing = {_norm_key(code): (mid, name, unit, erp_id, active) for mid, code, name, unit, erp_id, active in existing_rows}

        to_insert: list[dict] = []
        to_update: list[dict] = []
        for r in chunk:
            code = r["code"]
            active = not r.get("forbidden")
            cur = existing.get(_norm_key(code))
            if cur is None:
                if not active and not include_forbidden:
                    continue  # 常规同步时，中台从没用过的禁用物料不用建
                to_insert.append({
                    "code": code,
                    "name": _cut(r.get("name") or code, 128),
                    "spec": _cut(r.get("spec"), 255),
                    "unit": _cut(r.get("unit") or "个", 16),
                    "category": _cut(r.get("category"), 64),
                    "erp_id": r.get("erp_id") or None,
                    "active": active,
                    "synced_at": now,
                    "updated_at": now,
                })
                stats["created"] += 1
            else:
                mid, cur_name, cur_unit, cur_erp_id, cur_active = cur
                stats["updated"] += 1
                if cur_active is not None and bool(cur_active) != active:
                    stats["disabled" if not active else "enabled"] += 1
                to_update.append({
                    "id": mid,
                    "name": _cut(r.get("name") or cur_name or code, 128),
                    "spec": _cut(r.get("spec"), 255),
                    "unit": _cut(r.get("unit") or cur_unit or "个", 16),
                    "category": _cut(r.get("category"), 64),
                    "erp_id": r.get("erp_id") or cur_erp_id,
                    "active": active,
                    "synced_at": now,
                    "updated_at": now,
                })

        if to_insert:
            await db.execute(_upsert_insert_stmt(dialect, to_insert))
        if to_update:
            await db.execute(update(Material), to_update)
            had_updates = True

    if had_updates:
        for obj in list(db.identity_map.values()):
            if isinstance(obj, Material):
                db.expire(obj)
    await db.flush()
    return stats


async def sync_materials(
    db: AsyncSession,
    full: bool = False,
    reader=None,
    *,
    commit_batches: bool = False,
) -> dict:
    """拉取并写入。full=True 时忽略水位全量拉取。

    reader 支持 iter_material_pages 时按页流式拉取与分批落库，降低内存占用并在 commit_batches=True 时逐批提交。"""
    jr = await _job(db)
    since = None
    if not full and jr.last_key:
        try:
            since = datetime.fromisoformat(jr.last_key) - OVERLAP
        except ValueError:
            since = None
    own = reader is None
    reader = reader or make_reader()
    can_commit_batches = commit_batches and not db.in_nested_transaction()
    stats = {"fetched": 0, "created": 0, "updated": 0, "disabled": 0, "enabled": 0}
    max_mark: datetime | None = None

    def _track_mark(dt: datetime | None) -> None:
        nonlocal max_mark
        if dt is not None and (max_mark is None or dt > max_mark):
            max_mark = dt

    iter_pages = getattr(reader, "iter_material_pages", None)
    try:
        if callable(iter_pages):
            case_insensitive = _dialect_name(db) == "mysql"
            seen_mod: dict[str, datetime] = {}
            async for page in iter_pages(since):
                stats["fetched"] += len(page)
                filtered: list[dict] = []
                for r in page:
                    _track_mark(r.get("modified_at"))
                    code = (r.get("code") or "").strip()
                    if not code:
                        continue
                    k = code.casefold() if case_insensitive else code
                    mod = r.get("modified_at") or datetime.min
                    prev_mod = seen_mod.get(k)
                    if prev_mod is not None and mod < prev_mod:
                        continue
                    seen_mod[k] = mod
                    filtered.append(r)
                if not filtered:
                    continue
                st = await apply_materials(db, filtered)
                for key in ("created", "updated", "disabled", "enabled"):
                    stats[key] += st[key]
                if can_commit_batches:
                    await db.commit()
        else:
            rows = await _maybe(reader.fetch_materials(since))
            for r in rows:
                _track_mark(r.get("modified_at"))
            stats = await apply_materials(db, rows)
            if can_commit_batches:
                await db.commit()
    finally:
        if own and hasattr(reader, "close"):
            await _maybe(reader.close())

    if max_mark is not None:
        jr.last_key = max_mark.isoformat(timespec="seconds")
    elif not jr.last_key:
        jr.last_key = clock.now().isoformat(timespec="seconds")
    stats["mode"] = "full" if since is None else "incremental"
    stats["since"] = since.isoformat(sep=" ", timespec="seconds") if since else None
    jr.last_run_at = clock.now()
    jr.last_result = json.dumps(stats, ensure_ascii=False)
    await put_job(db, jr)
    stamp = jr.last_run_at.isoformat(sep=" ", timespec="seconds")
    await kv_set(db, "k3_material_attempt", {"attempt_at": stamp, "success_at": stamp})
    await close_todos_bulk(db, "material_sync", [0], ("SYNC_FAIL",))
    log.info(
        "material sync finished: mode=%s fetched=%d created=%d updated=%d disabled=%d enabled=%d",
        stats["mode"], stats["fetched"], stats["created"], stats["updated"], stats["disabled"], stats["enabled"],
    )
    return stats


async def record_failure(db: AsyncSession, exc: Exception) -> str:
    """手动和定时共用失败记录。保留最近成功水位，避免将上游 URL 或响应原文写入待办。"""
    log.error("material sync failed (%s)", type(exc).__name__)
    if not db.in_nested_transaction():
        await db.rollback()
    job = await get_job(db, JOB)
    message = "金蝶物料同步失败，请检查接口配置与运行日志"
    await kv_set(db, "k3_material_attempt", {
        "attempt_at": clock.now().isoformat(sep=" ", timespec="seconds"),
        "success_at": job.last_run_at.isoformat(sep=" ", timespec="seconds") if job and job.last_run_at else None,
        "error": message,
    })
    for a in await users_with_role(db, "ADMIN"):
        await add_todo(db, a.id, "SYNC_FAIL", message, "material_sync", 0, dedupe=True)
    return message


async def daily_sync(db: AsyncSession) -> dict | None:
    """每日定时任务调用：没配置就跳过；失败不影响其他任务，通知管理员。"""
    if not settings.k3_enabled:
        return None
    try:
        if db.in_nested_transaction():
            async with db.begin_nested():
                return await sync_materials(db)
        return await sync_materials(db, commit_batches=True)
    except Exception as e:  # noqa: BLE001  接口失败只记录，不中断每日任务
        return {"error": await record_failure(db, e)}

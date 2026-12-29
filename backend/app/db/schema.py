"""启动时数据库表结构自动建表（单一 SQL 源 V1__init.sql）与严格校验。

规则：
1. 库级干净与独立性校验：严禁存在模型未定义的多余表（残留旧表/临时表/分表）、数据库视图、
   数据库触发器、水平分区表，MySQL 下每张业务表须使用 InnoDB + utf8mb4；
2. 已存在的业务表必须逐项校验（禁止物理外键、字段增缺、字段顺序、类型与长度/精度、可空性、
   默认值、主键、唯一约束、普通索引增缺），发现任意问题立即抛出 RuntimeError 阻止服务启动，
   绝不在运行时执行 ALTER TABLE 补列或改列；
3. 仅在空库执行 app/db/migration/V1__init.sql 的全部建表语句，非空库缺表也必须拒绝启动；
4. 建表完成后全量复核全部 22 张模型定义表，确保库内结构与 models.py / V1__init.sql 完全一致。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import logging
import re
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from sqlalchemy import UniqueConstraint, inspect, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncEngine

from . import Base
from . import models as _models  # noqa: F401  确保所有 ORM 模型均已注册到 Base.metadata

log = logging.getLogger("rmlm")

INIT_SQL_PATH = Path(__file__).resolve().parent / "migration" / "V1__init.sql"
_SCHEMA_LOCK_NAME = "rmlm_schema_init"
_SCHEMA_LOCK_TIMEOUT = 30


def load_init_table_ddls(sql_path: Path | None = None) -> dict[str, str]:
    """在执行第一条 DDL 前校验完整脚本，禁止跳过未识别语句或只初始化部分表。"""
    sql_path = sql_path or INIT_SQL_PATH
    raw_sql = sql_path.read_text(encoding="utf-8")
    exec_sql = "\n".join(ln for ln in raw_sql.splitlines() if not ln.lstrip().startswith("--"))
    ddls: dict[str, str] = {}
    statements = exec_sql.strip().split(";")
    if statements[-1]:
        raise RuntimeError(f"{sql_path.name} 末尾语句不完整")
    for raw_stmt in statements[:-1]:
        stmt = raw_stmt.strip()
        if re.fullmatch(r"SET\s+NAMES\s+utf8mb4", stmt, re.IGNORECASE):
            continue
        match = re.fullmatch(
            r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`([a-z0-9_]+)`\s*\((.*?)\)\s*"
            r"ENGINE=InnoDB\s+DEFAULT\s+CHARSET=utf8mb4\s+COLLATE=utf8mb4_0900_ai_ci\s+COMMENT='[^']+'",
            stmt, flags=re.IGNORECASE | re.DOTALL,
        )
        if not match:
            raise RuntimeError(f"{sql_path.name} 包含非标准建表语句：{stmt[:80]}")
        name, body = match.groups()
        if name in ddls or name not in Base.metadata.tables:
            raise RuntimeError(f"{sql_path.name} 存在重复或未声明的表：{name}")
        columns = re.findall(r"^\s*`([a-z0-9_]+)`\s+", body, re.MULTILINE)
        if columns != list(Base.metadata.tables[name].columns.keys()):
            raise RuntimeError(f"{sql_path.name} 表 `{name}` 的字段或顺序与模型不一致")
        ddls[name] = stmt + ";"
    missing = sorted(set(Base.metadata.tables) - set(ddls))
    if missing:
        raise RuntimeError(f"{sql_path.name} 缺少建表语句：{', '.join(missing)}")
    return ddls


def _norm_default(val: object) -> str | None:
    """将 V1__init.sql 或数据库反射的列默认值归一为可跨 MySQL 8 / SQLite 比对的标准表示。"""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() == "NULL":
        return None
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        s = s[1:-1].replace("''", "'")
    if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
        try:
            d = Decimal(s)
        except InvalidOperation:
            return s
        if d == 0:
            return "0"
        fixed = format(d, "f")
        if "." in fixed:
            fixed = fixed.rstrip("0").rstrip(".")
        return fixed
    return s


def load_init_table_defaults(sql_path: Path | None = None) -> dict[str, dict[str, str | None]]:
    """解析 V1__init.sql 中每张表各列的默认值定义，返回 {table_name: {col_name: norm_default}}。"""
    ddls = load_init_table_ddls(sql_path)
    out: dict[str, dict[str, str | None]] = {}
    for tname, ddl in ddls.items():
        col_defs: dict[str, str | None] = {}
        for raw_line in ddl.splitlines()[1:]:
            line = raw_line.strip().rstrip(",")
            if not line or line.startswith(")"):
                continue
            m_col = re.match(
                r"^`([a-z0-9_]+)`\s+[A-Z0-9]+(?:\(\d+(?:,\s*\d+)?\))?\s+(?:NOT\s+NULL|NULL)\b(.*)$",
                line,
                flags=re.IGNORECASE,
            )
            if not m_col:
                continue
            cname = m_col.group(1)
            rest = re.sub(r"\bCOMMENT\s+'(?:''|[^'])*'", "", m_col.group(2), flags=re.IGNORECASE)
            m_def = re.search(
                r"\bDEFAULT\s+('(?:''|[^'])*'|-?\d+(?:\.\d+)?|NULL)(?=$|\s|,)",
                rest,
                flags=re.IGNORECASE,
            )
            col_defs[cname] = _norm_default(m_def.group(1)) if m_def else None
        out[tname] = col_defs
    return out


def _mysql_ddl_to_sqlite_statements(tname: str, mysql_ddl: str) -> list[str]:
    """将 V1__init.sql 中的单张 MySQL 8 建表语句转换为等价的 SQLite 建表 + 建索引语句（用于本地测试库）。"""
    stmt = re.sub(r"COMMENT\s+'[^']*'", "", mysql_ddl)
    stmt = re.sub(r"\bTINYINT\(1\)", "BOOLEAN", stmt)
    stmt = re.sub(r"\bMEDIUMTEXT\b", "TEXT", stmt)
    stmt = re.sub(r"\)\s*ENGINE=InnoDB[^;]*;", ");", stmt)

    has_autoinc_id = bool(re.search(r"`id`\s+INT\s+NOT\s+NULL\s+AUTO_INCREMENT", stmt, re.IGNORECASE))
    if has_autoinc_id:
        stmt = re.sub(
            r"`id`\s+INT\s+NOT\s+NULL\s+AUTO_INCREMENT",
            "`id` INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT",
            stmt,
            flags=re.IGNORECASE,
        )
    else:
        stmt = re.sub(r"\bAUTO_INCREMENT\b", "", stmt, flags=re.IGNORECASE)

    idx_ddls: list[str] = []
    out_lines: list[str] = []
    for ln in stmt.splitlines():
        if has_autoinc_id and re.match(r"^\s*PRIMARY\s+KEY\s*\(`id`\)\s*,?\s*$", ln, re.IGNORECASE):
            continue
        m_k = re.match(r"^\s*KEY\s+`([a-z0-9_]+)`\s*(\(.+?\))\s*,?\s*$", ln, re.IGNORECASE)
        if m_k:
            idx_ddls.append(f"CREATE INDEX IF NOT EXISTS `{m_k.group(1)}` ON `{tname}` {m_k.group(2)}")
            continue
        ln = re.sub(r"^(\s*)UNIQUE\s+KEY\s+`[^`]+`\s*", r"\1UNIQUE ", ln, flags=re.IGNORECASE)
        out_lines.append(ln)

    create_ddl = re.sub(r",(\s*\))", r"\1", "\n".join(out_lines)).rstrip(";").strip()
    return [create_ddl, *idx_ddls]


def _norm_sql_type(col_type, dialect) -> str:
    """将模型列类型或数据库反射列类型归一为可比对的标准类型签名（兼容 MySQL 8 与 SQLite）。"""
    compiled = col_type.compile(dialect=dialect).upper()
    compiled = re.sub(r"\s+CHARACTER\s+SET\s+\S+", "", compiled)
    compiled = re.sub(r"\s+COLLATE\s+\S+", "", compiled)
    compiled = re.sub(r"\s+", " ", compiled).strip()

    if compiled in ("BOOL", "BOOLEAN", "TINYINT(1)", "TINYINT"):
        return "BOOL"
    m_int = re.fullmatch(r"(?:INTEGER|INT)(?:\(\d+\))?(\s+UNSIGNED)?", compiled)
    if m_int:
        return "INT UNSIGNED" if m_int.group(1) else "INT"
    m_dec = re.fullmatch(r"(?:NUMERIC|DECIMAL)\(\s*(\d+)\s*,\s*(\d+)\s*\)", compiled)
    if m_dec:
        return f"DECIMAL({m_dec.group(1)}, {m_dec.group(2)})"
    m_vc = re.fullmatch(r"VARCHAR\(\s*(\d+)\s*\)", compiled)
    if m_vc:
        return f"VARCHAR({m_vc.group(1)})"
    return compiled


def _fmt_cols(cols: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"`{c}`" for c in cols) + ")"


def _inspect_mysql_hygiene(bind: Engine | Connection, expected_tables: set[str], existing_tables: set[str]) -> list[str]:
    """MySQL 8 专属干净与独立性校验：禁止分区表、触发器，要求 InnoDB + utf8mb4。"""
    issues: list[str] = []

    def _run(conn: Connection) -> None:
        parts = conn.execute(
            text(
                "SELECT TABLE_NAME, PARTITION_NAME FROM information_schema.PARTITIONS "
                "WHERE TABLE_SCHEMA = DATABASE() AND PARTITION_NAME IS NOT NULL "
                "ORDER BY TABLE_NAME, PARTITION_NAME"
            )
        ).fetchall()
        if parts:
            by_tbl: dict[str, list[str]] = {}
            for tname, pname in parts:
                by_tbl.setdefault(str(tname), []).append(str(pname))
            for tname, pnames in sorted(by_tbl.items()):
                issues.append(f"表 `{tname}` 存在禁止的数据库分区（禁止分表/分区）：{', '.join(pnames)}")

        triggers = conn.execute(
            text(
                "SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE FROM information_schema.TRIGGERS "
                "WHERE TRIGGER_SCHEMA = DATABASE() ORDER BY TRIGGER_NAME"
            )
        ).fetchall()
        if triggers:
            desc = ", ".join(f"`{t}`(on `{tbl}`)" for t, tbl in triggers)
            issues.append(f"存在禁止的数据库触发器：{desc}")

        tbl_rows = conn.execute(
            text(
                "SELECT TABLE_NAME, ENGINE, TABLE_COLLATION FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'"
            )
        ).fetchall()
        for tname, eng_name, collation in tbl_rows:
            tname_s = str(tname)
            if tname_s not in expected_tables or tname_s not in existing_tables:
                continue
            if (eng_name or "").upper() != "INNODB":
                issues.append(f"表 `{tname_s}` 存储引擎不匹配：库中为 {eng_name}，要求 InnoDB")
            if not (collation or "").lower().startswith("utf8mb4_"):
                issues.append(f"表 `{tname_s}` 字符集排序规则不匹配：库中为 {collation}，要求 utf8mb4")

    if isinstance(bind, Connection):
        _run(bind)
    else:
        with bind.connect() as conn:
            _run(conn)
    return issues


def inspect_schema_issues(bind: Engine | Connection, *, only_existing: bool = False) -> list[str]:
    """检查数据库表结构与 models.py / V1__init.sql 的一致性，返回全部问题列表（空列表表示完全通过）。"""
    insp = inspect(bind)
    existing = set(insp.get_table_names())
    expected = set(Base.metadata.tables.keys())
    dialect = bind.dialect
    issues: list[str] = []

    extra_tables = sorted(existing - expected)
    if extra_tables:
        issues.append(
            f"存在模型未定义的多余表（请保持库表干净独立，清理遗留表/临时表/分表）："
            f"{', '.join(f'`{t}`' for t in extra_tables)}"
        )

    views = sorted(insp.get_view_names())
    if views:
        issues.append(f"存在未声明的数据库视图：{', '.join(f'`{v}`' for v in views)}")

    if dialect.name == "mysql":
        issues.extend(_inspect_mysql_hygiene(bind, expected, existing))

    init_defaults = load_init_table_defaults() if existing else {}

    for table in Base.metadata.tables.values():
        tname = table.name
        if tname not in existing:
            if not only_existing:
                issues.append(f"缺少表 `{tname}`")
            continue

        fks = insp.get_foreign_keys(tname)
        if fks:
            fk_desc = ", ".join(
                f"{_fmt_cols(tuple(fk.get('constrained_columns') or ()))} -> `{fk.get('referred_table')}`"
                for fk in fks
            )
            issues.append(f"表 `{tname}` 存在禁止的数据库物理外键：{fk_desc}")

        raw_db_cols = insp.get_columns(tname)
        db_cols = {c["name"]: c for c in raw_db_cols}
        model_cols = {c.name: c for c in table.columns}

        missing_cols = [name for name in model_cols if name not in db_cols]
        if missing_cols:
            issues.append(f"表 `{tname}` 缺少字段：{', '.join(f'`{c}`' for c in missing_cols)}")

        extra_cols = sorted(name for name in db_cols if name not in model_cols)
        if extra_cols:
            issues.append(f"表 `{tname}` 存在模型未定义的多余字段：{', '.join(f'`{c}`' for c in extra_cols)}")

        if not missing_cols and not extra_cols:
            db_order = [c["name"] for c in raw_db_cols]
            model_order = list(model_cols.keys())
            if db_order != model_order:
                issues.append(
                    f"表 `{tname}` 字段顺序与 V1__init.sql / models.py 不一致（疑似存在事后补列，请按唯一建表脚本完整建表）："
                    f"库中为 {_fmt_cols(tuple(db_order))}，要求 {_fmt_cols(tuple(model_order))}"
                )

        sql_defaults = init_defaults.get(tname, {})
        for cname, mcol in model_cols.items():
            dcol = db_cols.get(cname)
            if dcol is None:
                continue
            want_type = _norm_sql_type(mcol.type, dialect)
            have_type = _norm_sql_type(dcol["type"], dialect)
            if have_type != want_type:
                issues.append(
                    f"表 `{tname}`.`{cname}` 类型不匹配：库中为 {have_type}，模型要求 {want_type}"
                )
            want_null = bool(mcol.nullable)
            have_null = bool(dcol.get("nullable", True))
            if have_null != want_null:
                issues.append(
                    f"表 `{tname}`.`{cname}` 可空性不匹配："
                    f"库中为 {'NULL' if have_null else 'NOT NULL'}，"
                    f"模型要求 {'NULL' if want_null else 'NOT NULL'}"
                )
            if cname in sql_defaults:
                want_def = sql_defaults[cname]
                have_def = _norm_default(dcol.get("default"))
                if have_def != want_def:
                    issues.append(
                        f"表 `{tname}`.`{cname}` 默认值不匹配："
                        f"库中为 {have_def!r}，V1__init.sql 要求 {want_def!r}"
                    )

        want_pk = tuple(c.name for c in table.primary_key.columns)
        have_pk = tuple((insp.get_pk_constraint(tname) or {}).get("constrained_columns") or ())
        if have_pk != want_pk:
            issues.append(f"表 `{tname}` 主键不匹配：库中为 {_fmt_cols(have_pk)}，模型要求 {_fmt_cols(want_pk)}")

        want_uniques = (
            {(c.name,) for c in table.columns if c.unique}
            | {tuple(c.name for c in idx.columns) for idx in table.indexes if idx.unique}
            | {tuple(c.name for c in cons.columns) for cons in table.constraints if isinstance(cons, UniqueConstraint)}
        )
        raw_indexes = insp.get_indexes(tname)
        have_uniques = (
            {tuple(uc["column_names"]) for uc in insp.get_unique_constraints(tname) if uc.get("column_names")}
            | {tuple(idx["column_names"]) for idx in raw_indexes if idx.get("unique") and idx.get("column_names")}
        )
        missing_uniques = sorted(want_uniques - have_uniques)
        if missing_uniques:
            issues.append(f"表 `{tname}` 缺少唯一约束/索引：{', '.join(_fmt_cols(u) for u in missing_uniques)}")
        extra_uniques = sorted(have_uniques - want_uniques)
        if extra_uniques:
            issues.append(f"表 `{tname}` 存在模型未定义的唯一约束/索引：{', '.join(_fmt_cols(u) for u in extra_uniques)}")

        want_indexes = {tuple(c.name for c in idx.columns) for idx in table.indexes if not idx.unique}
        have_indexes = {tuple(idx["column_names"]) for idx in raw_indexes if not idx.get("unique") and idx.get("column_names")}
        missing_indexes = sorted(want_indexes - have_indexes)
        if missing_indexes:
            issues.append(f"表 `{tname}` 缺少索引：{', '.join(_fmt_cols(i) for i in missing_indexes)}")
        extra_indexes = sorted(have_indexes - want_indexes)
        if extra_indexes:
            issues.append(f"表 `{tname}` 存在模型未定义的多余索引：{', '.join(_fmt_cols(i) for i in extra_indexes)}")

    return issues


def verify_schema(bind: Engine | Connection, *, only_existing: bool = False) -> None:
    """严格校验数据库表结构；发现任意问题则记录错误日志并抛出 RuntimeError 阻止服务启动。"""
    issues = inspect_schema_issues(bind, only_existing=only_existing)
    if issues:
        detail = "\n".join(f"  - {item}" for item in issues)
        msg = f"数据库表结构校验失败（共 {len(issues)} 项），服务拒绝启动：\n{detail}"
        log.error(msg)
        raise RuntimeError(msg)


@contextmanager
def _mysql_schema_lock(engine: Engine):
    """多工作进程同时启动时用 MySQL 命名锁串行化建表与校验，避免并发建表冲突。"""
    if engine.dialect.name != "mysql":
        yield
        return
    with engine.connect() as conn:
        got = conn.execute(
            text("SELECT GET_LOCK(:name, :timeout)"),
            {"name": _SCHEMA_LOCK_NAME, "timeout": _SCHEMA_LOCK_TIMEOUT},
        ).scalar()
        if got != 1:
            raise RuntimeError(f"获取数据库建表锁 {_SCHEMA_LOCK_NAME} 超时，服务拒绝启动")
        try:
            yield
        finally:
            try:
                conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": _SCHEMA_LOCK_NAME})
            except Exception:
                log.warning("释放数据库建表锁 %s 失败", _SCHEMA_LOCK_NAME, exc_info=True)


@asynccontextmanager
async def mysql_schema_lock_async(engine: AsyncEngine):
    """异步多进程启动锁：串行化建表、结构校验与初始种子写入，避免多个 uvicorn worker 并发建表/插种子冲突。"""
    if engine.dialect.name != "mysql":
        yield
        return
    async with engine.connect() as conn:
        got = (
            await conn.execute(
                text("SELECT GET_LOCK(:name, :timeout)"),
                {"name": _SCHEMA_LOCK_NAME, "timeout": _SCHEMA_LOCK_TIMEOUT},
            )
        ).scalar()
        if got != 1:
            raise RuntimeError(f"获取数据库建表锁 {_SCHEMA_LOCK_NAME} 超时，服务拒绝启动")
        try:
            yield
        finally:
            try:
                await conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": _SCHEMA_LOCK_NAME})
            except Exception:
                log.warning("释放数据库建表锁 %s 失败", _SCHEMA_LOCK_NAME, exc_info=True)


def _ensure_on_sync_bind(conn: Connection) -> None:
    if not inspect(conn).get_table_names():
        # 即使没有表，残留的视图等对象也必须在第一条建表语句前拦截。
        verify_schema(conn, only_existing=True)
        ddls = load_init_table_ddls()
        for name, ddl in ddls.items():
            if conn.dialect.name == "sqlite":
                for statement in _mysql_ddl_to_sqlite_statements(name, ddl):
                    conn.execute(text(statement))
            else:
                conn.execute(text(ddl))
        log.info("schema: 已按 V1__init.sql 在空库创建全部 %d 张表", len(ddls))
    verify_schema(conn)


def ensure_schema(engine: Engine) -> None:
    """同步建表与严格校验（供离线工具与同步 SQLite 单测使用）。"""
    with _mysql_schema_lock(engine), engine.begin() as conn:
        _ensure_on_sync_bind(conn)


async def verify_schema_async(engine: AsyncEngine | None = None, *, only_existing: bool = False) -> None:
    """异步严格校验数据库表结构。"""
    from . import engine as default_engine

    eng = engine or default_engine
    async with eng.connect() as conn:
        await conn.run_sync(lambda sc: verify_schema(sc, only_existing=only_existing))


async def ensure_schema_async(engine: AsyncEngine | None = None, *, hold_lock: bool = True) -> None:
    """异步启动自动建表并严格校验表结构（在异步引擎连接上通过 run_sync 完成反射与建表）。"""
    from . import engine as default_engine

    eng = engine or default_engine
    if hold_lock:
        async with mysql_schema_lock_async(eng):
            async with eng.begin() as conn:
                await conn.run_sync(_ensure_on_sync_bind)
    else:
        async with eng.begin() as conn:
            await conn.run_sync(_ensure_on_sync_bind)

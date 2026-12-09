"""启动时数据库表结构自动建表（单一 SQL 源 V1__init.sql）与严格校验。

规则：
1. 已存在的业务表必须逐项校验（字段增缺、类型与长度/精度、可空性、主键、禁止物理外键、唯一约束、普通索引），
   发现任意问题立即抛出 RuntimeError 阻止服务启动，绝不在运行时执行 ALTER TABLE 补列或改列；
2. 尚未创建的业务表由服务启动时直接执行 app/db/migration/V1__init.sql 中对应的完整建表语句一次性创建
   （独立表、不分表、无物理外键）；
3. 建表完成后全量复核全部 23 张模型定义表，确保库内结构与 models.py 完全一致。
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import UniqueConstraint, inspect, text
from sqlalchemy.engine import Engine

from . import Base
from . import models as _models  # noqa: F401  确保所有 ORM 模型均已注册到 Base.metadata

log = logging.getLogger("rmlm")

INIT_SQL_PATH = Path(__file__).resolve().parent / "migration" / "V1__init.sql"
_SCHEMA_LOCK_NAME = "rmlm_schema_init"
_SCHEMA_LOCK_TIMEOUT = 30


def load_init_table_ddls(sql_path: Path = INIT_SQL_PATH) -> dict[str, str]:
    """解析唯一建表脚本 V1__init.sql，返回 {table_name: CREATE TABLE IF NOT EXISTS ...;}。"""
    raw_sql = sql_path.read_text(encoding="utf-8")
    exec_sql = "\n".join(ln for ln in raw_sql.splitlines() if not ln.lstrip().startswith("--"))
    ddls: dict[str, str] = {}
    for m in re.finditer(
        r"(CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`([a-z0-9_]+)`\s*\(.*?\)\s*ENGINE=InnoDB[^;]*;)",
        exec_sql,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        ddls[m.group(2)] = m.group(1).strip()
    return ddls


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


def create_tables_from_init_sql(engine: Engine, table_names: list[str]) -> None:
    """按 V1__init.sql 为指定缺失表一次性建表（绝不执行 ALTER TABLE）。"""
    if not table_names:
        return
    ddls = load_init_table_ddls()
    missing_in_sql = [t for t in table_names if t not in ddls]
    if missing_in_sql:
        raise RuntimeError(f"{INIT_SQL_PATH} 缺少建表语句：{', '.join(missing_in_sql)}")

    is_mysql = engine.dialect.name == "mysql"
    with engine.begin() as conn:
        for tname in table_names:
            ddl = ddls[tname]
            if is_mysql:
                conn.execute(text(ddl))
            else:
                for sql_stmt in _mysql_ddl_to_sqlite_statements(tname, ddl):
                    conn.execute(text(sql_stmt))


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


def inspect_schema_issues(engine: Engine, *, only_existing: bool = False) -> list[str]:
    """检查数据库表结构与 models.py 的一致性，返回全部问题列表（空列表表示完全通过）。"""
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    dialect = engine.dialect
    issues: list[str] = []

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

        db_cols = {c["name"]: c for c in insp.get_columns(tname)}
        model_cols = {c.name: c for c in table.columns}

        missing_cols = [name for name in model_cols if name not in db_cols]
        if missing_cols:
            issues.append(f"表 `{tname}` 缺少字段：{', '.join(f'`{c}`' for c in missing_cols)}")

        extra_cols = sorted(name for name in db_cols if name not in model_cols)
        if extra_cols:
            issues.append(f"表 `{tname}` 存在模型未定义的多余字段：{', '.join(f'`{c}`' for c in extra_cols)}")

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

    return issues


def verify_schema(engine: Engine | None = None, *, only_existing: bool = False) -> None:
    """严格校验数据库表结构；发现任意问题则记录错误日志并抛出 RuntimeError 阻止服务启动。"""
    from . import engine as default_engine

    eng = engine or default_engine
    issues = inspect_schema_issues(eng, only_existing=only_existing)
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


def ensure_schema(engine: Engine | None = None) -> None:
    """启动时自动建表并严格校验表结构：
    1. 先检查数据库中已存在的业务表，有任意问题直接报错阻止启动；
    2. 为缺失的业务表直接执行 V1__init.sql 中的完整建表语句一次性建表（无外键、无 ALTER 补列）；
    3. 全量复核全部 23 张表，确保结构完整一致。
    """
    from . import engine as default_engine

    eng = engine or default_engine
    with _mysql_schema_lock(eng):
        verify_schema(eng, only_existing=True)
        existing_before = set(inspect(eng).get_table_names())
        missing = [t.name for t in Base.metadata.tables.values() if t.name not in existing_before]
        if missing:
            create_tables_from_init_sql(eng, missing)
            log.info("schema: 已按 V1__init.sql 自动创建 %d 张缺失表：%s", len(missing), ", ".join(missing))
        verify_schema(eng, only_existing=False)

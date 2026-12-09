"""服务启动自动建表与已存在表严格结构检查测试。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects import mysql

from app import db as dbmod
from app.main import app
from app.db.schema import _norm_sql_type, ensure_schema, inspect_schema_issues, verify_schema

REPO_ROOT = Path(__file__).resolve().parents[2]


def _fresh_engine(tmp_path: Path, name: str = "schema.db"):
    return create_engine(f"sqlite:///{tmp_path / name}", future=True)


def test_empty_db_auto_creates_all_tables_and_is_idempotent(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        assert inspect(eng).get_table_names() == []
        ensure_schema(eng)
        assert set(inspect(eng).get_table_names()) == set(dbmod.Base.metadata.tables)
        assert inspect_schema_issues(eng) == []
        # 重复执行幂等通过
        ensure_schema(eng)
    finally:
        eng.dispose()


def test_missing_tables_auto_created_when_existing_tables_valid(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `seq`"))
            conn.execute(text("DROP TABLE `wecom_member`"))
        assert "seq" not in inspect(eng).get_table_names()
        ensure_schema(eng)
        assert {"seq", "wecom_member"} <= set(inspect(eng).get_table_names())
        assert inspect_schema_issues(eng) == []
    finally:
        eng.dispose()


def test_existing_table_missing_column_blocks_startup_without_creating_other_tables(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `seq`"))
            conn.execute(text("DROP TABLE `material`"))
            conn.execute(text("""
                CREATE TABLE `material` (
                    `id` INTEGER NOT NULL PRIMARY KEY,
                    `code` VARCHAR(64) NOT NULL UNIQUE,
                    `name` VARCHAR(128) NOT NULL,
                    `spec` VARCHAR(255),
                    `unit` VARCHAR(16) NOT NULL,
                    `unit_price` NUMERIC(14, 4),
                    `category` VARCHAR(64),
                    `active` BOOLEAN NOT NULL DEFAULT 1,
                    `erp_id` INTEGER,
                    `updated_at` DATETIME NOT NULL
                )
            """))
        with pytest.raises(RuntimeError) as exc_info:
            ensure_schema(eng)
        msg = str(exc_info.value)
        assert "material" in msg and "synced_at" in msg and "拒绝启动" in msg
        # 校验在建表之前触发，未触发自动建表也不做补列
        assert "seq" not in inspect(eng).get_table_names()
        assert "synced_at" not in {c["name"] for c in inspect(eng).get_columns("material")}
    finally:
        eng.dispose()


def test_existing_table_extra_column_blocks_startup(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("ALTER TABLE `project` ADD COLUMN `customer_code` VARCHAR(32)"))
        with pytest.raises(RuntimeError, match=r"project.*多余字段.*customer_code"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_existing_table_type_or_length_mismatch_blocks_startup(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `material_code`"))
            conn.execute(text("""
                CREATE TABLE `material_code` (
                    `id` INTEGER NOT NULL PRIMARY KEY,
                    `code` VARCHAR(32) NOT NULL UNIQUE,
                    `line_id` INTEGER NOT NULL,
                    `parent_code` VARCHAR(64),
                    `source` VARCHAR(8) NOT NULL DEFAULT 'RM',
                    `layer` INTEGER NOT NULL,
                    `qty_init` NUMERIC(14, 3) NOT NULL,
                    `replaced` BOOLEAN NOT NULL,
                    `replaced_at` DATETIME,
                    `created_at` DATETIME NOT NULL
                )
            """))
            conn.execute(text("CREATE INDEX ix_material_code_line_id ON material_code (line_id)"))
        with pytest.raises(RuntimeError, match=r"material_code.*code.*VARCHAR\(32\).*VARCHAR\(64\)"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_existing_table_nullability_and_pk_mismatch_block_startup(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `seq`"))
            conn.execute(text("""
                CREATE TABLE `seq` (
                    `name` VARCHAR(32) NULL,
                    `value` INTEGER NULL
                )
            """))
        issues = inspect_schema_issues(eng, only_existing=True)
        joined = "\n".join(issues)
        assert "主键不匹配" in joined
        assert "可空性不匹配" in joined
        with pytest.raises(RuntimeError, match="拒绝启动"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_existing_table_with_physical_foreign_key_blocks_startup(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `req_item`"))
            conn.execute(text("""
                CREATE TABLE `req_item` (
                    `id` INTEGER NOT NULL PRIMARY KEY,
                    `req_id` INTEGER NOT NULL REFERENCES `requisition`(`id`),
                    `material_id` INTEGER NOT NULL,
                    `qty` NUMERIC(14, 3) NOT NULL
                )
            """))
            conn.execute(text("CREATE INDEX ix_req_item_req_id ON req_item (req_id)"))
            conn.execute(text("CREATE INDEX ix_req_item_material_id ON req_item (material_id)"))
        with pytest.raises(RuntimeError, match=r"req_item.*物理外键"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_existing_table_unique_and_index_mismatch_block_startup(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            # 1. 缺少普通索引
            conn.execute(text("DROP INDEX ix_req_item_req_id"))
            # 2. 存在模型未定义的唯一索引（如旧库遗留的 ledger_line.erp_line_id 唯一约束）
            conn.execute(text("CREATE UNIQUE INDEX ux_legacy_erp_line_id ON ledger_line (erp_line_id)"))
            # 3. 缺少唯一约束
            conn.execute(text("DROP TABLE `project`"))
            conn.execute(text("""
                CREATE TABLE `project` (
                    `id` INTEGER NOT NULL PRIMARY KEY,
                    `code` VARCHAR(64) NOT NULL,
                    `name` VARCHAR(255) NOT NULL,
                    `closed` BOOLEAN NOT NULL,
                    `source` VARCHAR(16) NOT NULL,
                    `updated_at` DATETIME NOT NULL
                )
            """))
        issues = inspect_schema_issues(eng, only_existing=True)
        joined = "\n".join(issues)
        assert "req_item" in joined and "缺少索引" in joined
        assert "ledger_line" in joined and "模型未定义的唯一约束/索引" in joined
        assert "project" in joined and "缺少唯一约束/索引" in joined
        with pytest.raises(RuntimeError, match="拒绝启动"):
            verify_schema(eng, only_existing=True)
    finally:
        eng.dispose()


def test_mysql_type_normalization_handles_reflection_variants():
    md = mysql.dialect()
    assert _norm_sql_type(mysql.INTEGER(display_width=11), md) == "INT"
    assert _norm_sql_type(mysql.TINYINT(display_width=1), md) == "BOOL"
    assert _norm_sql_type(mysql.VARCHAR(64, charset="utf8mb4", collation="utf8mb4_0900_ai_ci"), md) == "VARCHAR(64)"
    assert _norm_sql_type(mysql.DECIMAL(14, 3), md) == "DECIMAL(14, 3)"
    assert _norm_sql_type(mysql.MEDIUMTEXT(charset="utf8mb4", collation="utf8mb4_0900_ai_ci"), md) == "MEDIUMTEXT"
    assert _norm_sql_type(mysql.TEXT(charset="utf8mb4", collation="utf8mb4_0900_ai_ci"), md) == "TEXT"
    assert _norm_sql_type(mysql.MEDIUMTEXT(), md) != _norm_sql_type(mysql.TEXT(), md)


def test_tables_created_by_deploy_schema_sql_pass_verify_schema(tmp_path):
    """验证通过独立建表文件 deploy/schema.sql 建出的 23 张表可直接通过启动检查。"""
    sql_text = (REPO_ROOT / "deploy" / "schema.sql").read_text(encoding="utf-8")
    exec_sql = "\n".join(ln for ln in sql_text.splitlines() if not ln.lstrip().startswith("--"))
    exec_sql = re.sub(r"SET NAMES [^;]+;", "", exec_sql)
    exec_sql = re.sub(r"\bAUTO_INCREMENT\b", "", exec_sql)
    exec_sql = re.sub(r"COMMENT\s+'[^']*'", "", exec_sql)
    exec_sql = re.sub(r"\bTINYINT\(1\)", "BOOLEAN", exec_sql)
    exec_sql = re.sub(r"\bMEDIUMTEXT\b", "TEXT", exec_sql)
    exec_sql = re.sub(r"\)\s*ENGINE=InnoDB[^;]*;", ");", exec_sql)

    eng = _fresh_engine(tmp_path, "from_sql.db")
    try:
        with eng.begin() as conn:
            for stmt in [s.strip() for s in exec_sql.split(";") if s.strip()]:
                m_tbl = re.search(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`([a-z0-9_]+)`", stmt, re.I)
                assert m_tbl
                tname = m_tbl.group(1)
                idx_ddls: list[str] = []
                out_lines: list[str] = []
                for ln in stmt.splitlines():
                    m_k = re.match(r"^\s*KEY\s+`([a-z0-9_]+)`\s*(\(.+?\))\s*,?\s*$", ln)
                    if m_k:
                        idx_ddls.append(f"CREATE INDEX `{m_k.group(1)}` ON `{tname}` {m_k.group(2)}")
                        continue
                    ln = re.sub(r"^(\s*)UNIQUE\s+KEY\s+`[^`]+`\s*", r"\1UNIQUE ", ln)
                    out_lines.append(ln)
                create_ddl = re.sub(r",(\s*\))", r"\1", "\n".join(out_lines))
                conn.execute(text(create_ddl))
                for idx_ddl in idx_ddls:
                    conn.execute(text(idx_ddl))
        # 通过 deploy/schema.sql 建好的库必须 0 问题通过启动检查
        assert inspect_schema_issues(eng, only_existing=False) == []
        ensure_schema(eng)
    finally:
        eng.dispose()


def test_app_lifespan_refuses_to_start_when_existing_table_is_invalid(tmp_path):
    """端到端校验 FastAPI lifespan 启动阶段：已存在表有问题时应用启动直接失败。"""
    bad_url = f"sqlite:///{tmp_path / 'bad_lifespan.db'}"
    bad_eng = create_engine(bad_url, future=True)
    ensure_schema(bad_eng)
    with bad_eng.begin() as conn:
        conn.execute(text("DROP INDEX ix_todo_user_id"))
    bad_eng.dispose()

    orig_engine = dbmod.engine
    try:
        dbmod.rebind(bad_url)
        with pytest.raises(RuntimeError, match=r"todo.*缺少索引"):
            with TestClient(app):
                pass
    finally:
        dbmod.engine.dispose()
        dbmod.engine = orig_engine
        dbmod.SessionLocal.configure(bind=orig_engine)

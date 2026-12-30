"""空库完整初始化与非空库只校验测试。异常结构仅在隔离测试库构造。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Session

from app import db as dbmod
from app.core.config import settings
from app.core.dicts import SEED
from app.db import schema
from app.db.models import DictItem, HistoryLine, SysSetting, User
from app.db.schema import (
    _inspect_mysql_hygiene,
    _norm_default,
    _norm_sql_type,
    ensure_schema,
    inspect_schema_issues,
    verify_schema,
)
from app.main import app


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


def test_nonempty_db_missing_tables_refuses_startup_without_repair(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `seq`"))
            conn.execute(text("DROP TABLE `wecom_member`"))
        before = inspect(eng).get_table_names()
        with pytest.raises(RuntimeError, match="拒绝启动") as failure:
            ensure_schema(eng)
        assert "缺少表 `seq`" in str(failure.value)
        assert "缺少表 `wecom_member`" in str(failure.value)
        assert inspect(eng).get_table_names() == before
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


@pytest.mark.parametrize("legacy", [False, True], ids=["current", "legacy-doc-alloc-kind"])
def test_prebuilt_schema_is_checked_without_ddl_or_data_loss(tmp_path, legacy):
    eng = _fresh_engine(tmp_path)
    try:
        with eng.begin() as conn:
            for name, ddl in schema.load_init_table_ddls().items():
                if legacy and name == "doc_alloc":
                    # 模拟仍保留分摊性质的旧库，确保启动不会丢弃任何旧数据。
                    ddl = ddl.replace("`erp_line_id` INT", "`kind` VARCHAR(8) NOT NULL,\n    `erp_line_id` INT")
                for sql in schema._mysql_ddl_to_sqlite_statements(name, ddl):
                    conn.exec_driver_sql(sql)
            conn.exec_driver_sql("INSERT INTO seq (name, value) VALUES ('keep', 42)")

        @event.listens_for(eng, "before_cursor_execute")
        def check_no_ddl(conn, cursor, statement, parameters, context, executemany):
            assert not statement.lstrip().upper().startswith(("CREATE ", "ALTER ", "DROP "))

        if legacy:
            with pytest.raises(RuntimeError, match=r"doc_alloc.*多余字段.*kind"):
                ensure_schema(eng)
        else:
            ensure_schema(eng)
        with eng.connect() as conn:
            assert conn.exec_driver_sql("SELECT value FROM seq WHERE name='keep'").scalar_one() == 42
            assert ("kind" in {c["name"] for c in inspect(conn).get_columns("doc_alloc")}) == legacy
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


@pytest.mark.parametrize("fault", ["missing_table", "missing_column", "duplicate", "truncated", "extra_statement"])
def test_bad_sql_leaves_database_empty(tmp_path, monkeypatch, fault):
    """脚本末尾含错误也不能先把前面的表建进空库。"""
    sql = schema.INIT_SQL_PATH.read_text(encoding="utf-8")
    last = schema.load_init_table_ddls()["wecom_member"]
    if fault == "missing_table":
        sql = sql.replace(last, "")
    elif fault == "missing_column":
        sql = "\n".join(line for line in sql.splitlines() if "`direct_leader` VARCHAR" not in line)
    elif fault == "duplicate":
        sql += "\n" + last
    elif fault == "truncated":
        sql = sql.rstrip().removesuffix(";")
    else:
        sql += "\nSELECT 1;"
    path = tmp_path / "V1__init.sql"
    path.write_text(sql, encoding="utf-8")
    monkeypatch.setattr(schema, "INIT_SQL_PATH", path)
    eng = _fresh_engine(tmp_path)
    try:
        with pytest.raises(RuntimeError, match="V1__init.sql"):
            ensure_schema(eng)
        assert inspect(eng).get_table_names() == []
    finally:
        eng.dispose()


def test_view_only_database_is_not_empty(tmp_path):
    eng = _fresh_engine(tmp_path)
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql("CREATE VIEW v_old AS SELECT 1 AS id")
        with pytest.raises(RuntimeError, match="未声明的数据库视图"):
            ensure_schema(eng)
        assert inspect(eng).get_table_names() == []
    finally:
        eng.dispose()


@pytest.fixture
def app_database(tmp_path):
    """应用和断言使用同一个独立空库，测试结束恢复原连接。"""
    url = f"sqlite:///{tmp_path / 'lifespan.db'}"
    eng = create_engine(url)
    orig_engine = dbmod.engine
    try:
        dbmod.rebind(str(eng.url.set(drivername="sqlite+aiosqlite")))
        yield eng
    finally:
        eng.dispose()
        asyncio.run(dbmod.engine.dispose())
        dbmod.engine = orig_engine
        dbmod.SessionLocal.configure(bind=orig_engine)


def test_app_initializes_empty_db_and_preserves_records_on_restart(app_database, monkeypatch):
    """手动清库后首次启动只初始化管理员和字典，普通重启保留历史台账及自定义字典。"""
    monkeypatch.setattr(settings, "admin_password_sync", False)
    assert not inspect(app_database).get_table_names()
    with TestClient(app), Session(app_database) as db:
        assert inspect_schema_issues(app_database) == []
        admin = db.scalars(select(User)).one()
        assert admin.username == settings.admin_username and "ADMIN" in admin.role_set
        assert set(db.execute(select(DictItem.dict_type, DictItem.code))) == {
            (dtype, code) for dtype, items in SEED.items() for code, _, _ in items
        }
        assert db.scalar(select(SysSetting.key)) is None
        assert db.scalar(select(HistoryLine.id)) is None
        tl = db.scalars(select(DictItem).filter_by(dict_type="DOC_TYPE", code="TL")).one()
        tl.name = "测试退库单"
        db.add(HistoryLine(batch="HB-1", row_no=2, project_code="P1", project_source="SHEET",
                           doc_no="LL-1", qty=1, imported_by=admin.id))
        db.commit()

    with TestClient(app), Session(app_database) as db:
        assert db.scalars(select(HistoryLine.doc_no)).one() == "LL-1"
        assert db.scalars(select(DictItem.name).filter_by(dict_type="DOC_TYPE", code="TL")).one() == "测试退库单"
        assert db.scalars(select(User.username)).one() == settings.admin_username
        assert db.scalar(select(SysSetting.key)) is None


def test_app_lifespan_refuses_to_start_when_existing_table_is_invalid(app_database):
    """端到端校验 FastAPI lifespan 启动阶段：已存在表有问题时应用启动直接失败。"""
    ensure_schema(app_database)
    with app_database.begin() as conn:
        conn.execute(text("DROP INDEX ix_todo_user_id"))
    with pytest.raises(RuntimeError, match=r"todo.*缺少索引"):
        with TestClient(app):
            pass


def test_extra_undeclared_table_blocks_startup_without_creating_missing_tables(tmp_path):
    """库中残留模型未定义的旧表/临时表/分表时，必须拒绝启动且不继续建缺失表。"""
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `seq`"))
            conn.execute(text("CREATE TABLE `job_run` (`id` INTEGER PRIMARY KEY, `name` VARCHAR(32))"))
        with pytest.raises(RuntimeError, match=r"多余表.*job_run"):
            ensure_schema(eng)
        assert "seq" not in inspect(eng).get_table_names()
    finally:
        eng.dispose()


def test_undeclared_view_blocks_startup(tmp_path):
    """库中存在未声明的数据库视图时拒绝启动。"""
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("CREATE VIEW `v_users` AS SELECT `id`, `username` FROM `users`"))
        with pytest.raises(RuntimeError, match=r"未声明的数据库视图.*v_users"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_column_order_drift_from_post_hoc_add_column_blocks_startup(tmp_path):
    """模拟旧库字段在表尾，启动校验必须拦截。"""
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `project`"))
            conn.execute(text("""
                CREATE TABLE `project` (
                    `id` INTEGER NOT NULL PRIMARY KEY,
                    `code` VARCHAR(64) NOT NULL UNIQUE,
                    `name` VARCHAR(255) NOT NULL,
                    `closed` BOOLEAN NOT NULL DEFAULT 0,
                    `updated_at` DATETIME NOT NULL,
                    `source` VARCHAR(16) NOT NULL DEFAULT 'ERP'
                )
            """))
        with pytest.raises(RuntimeError, match=r"project.*字段顺序.*不一致"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_extra_non_unique_index_blocks_startup(tmp_path):
    """表上存在模型未定义的残留普通索引时拒绝启动。"""
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("CREATE INDEX `ix_project_legacy_name` ON `project` (`name`)"))
        with pytest.raises(RuntimeError, match=r"project.*多余索引.*name"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_column_default_mismatch_blocks_startup(tmp_path):
    """列默认值与唯一建表脚本 V1__init.sql 不一致时拒绝启动。"""
    eng = _fresh_engine(tmp_path)
    try:
        ensure_schema(eng)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE `project`"))
            conn.execute(text("""
                CREATE TABLE `project` (
                    `id` INTEGER NOT NULL PRIMARY KEY,
                    `code` VARCHAR(64) NOT NULL UNIQUE,
                    `name` VARCHAR(255) NOT NULL,
                    `closed` BOOLEAN NOT NULL DEFAULT 1,
                    `source` VARCHAR(16) NOT NULL,
                    `updated_at` DATETIME NOT NULL
                )
            """))
        issues = inspect_schema_issues(eng, only_existing=True)
        joined = "\n".join(issues)
        assert "project`.`closed" in joined and "默认值不匹配" in joined
        assert "project`.`source" in joined and "默认值不匹配" in joined
        with pytest.raises(RuntimeError, match="拒绝启动"):
            ensure_schema(eng)
    finally:
        eng.dispose()


def test_default_normalization_across_mysql_and_sqlite():
    assert _norm_default(None) is None
    assert _norm_default("NULL") is None
    assert _norm_default("'USER'") == "USER"
    assert _norm_default("0") == "0"
    assert _norm_default("'0'") == "0"
    assert _norm_default("0.000") == "0"
    assert _norm_default("'0.000'") == "0"
    assert _norm_default("'1'") == "1"


def test_mysql_hygiene_detects_partitions_triggers_engine_and_collation():
    """验证 MySQL 专属巡检可拦截分区表、触发器、非 InnoDB 引擎与非 utf8mb4 排序规则。"""
    class _Res:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, stmt):
            sql = str(stmt)
            if "information_schema.PARTITIONS" in sql:
                return _Res([("event", "p2026")])
            if "information_schema.TRIGGERS" in sql:
                return _Res([("trg_event_audit", "event")])
            if "information_schema.TABLES" in sql:
                return _Res([
                    ("users", "MyISAM", "utf8mb4_0900_ai_ci"),
                    ("project", "InnoDB", "latin1_swedish_ci"),
                    ("event", "InnoDB", "utf8mb4_0900_ai_ci"),
                ])
            return _Res([])

    class _Engine:
        def connect(self):
            return _Conn()

    issues = _inspect_mysql_hygiene(_Engine(), {"users", "project", "event"}, {"users", "project", "event"})
    joined = "\n".join(issues)
    assert "event" in joined and "禁止的数据库分区" in joined and "p2026" in joined
    assert "禁止的数据库触发器" in joined and "trg_event_audit" in joined
    assert "users" in joined and "存储引擎不匹配" in joined and "MyISAM" in joined
    assert "project" in joined and "字符集排序规则不匹配" in joined and "latin1_swedish_ci" in joined

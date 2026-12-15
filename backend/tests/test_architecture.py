"""架构分层、模块单向依赖、表归属写入边界与独立建表 DDL 守卫测试。"""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
import re

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
REPO_ROOT = Path(__file__).resolve().parents[2]

# 23 张独立表的唯一写入归属契约（平台基础设施表归 platform，审计日志归 middleware，其余 17 张业务表归各业务模块）
NON_MODULE_TABLE_OWNERS: dict[str, set[str]] = {
    "audit_log": {"middleware"},
    "seq": {"platform"},
    "sys_setting": {"platform"},
    "todo": {"platform"},
    "photo": {"platform"},
    "wecom_member": {"platform"},
}
# 启动种子脚本允许初始化的表
BOOTSTRAP_SEED_TABLES: set[str] = {"dict_item", "users", "sys_setting"}


def _collect_modules() -> dict[str, Path]:
    mods: dict[str, Path] = {}
    for p in sorted(APP_ROOT.rglob("*.py")):
        rel = p.relative_to(APP_ROOT).as_posix()[:-3]
        if rel == "__init__":
            continue
        name = rel[:-9] if rel.endswith("/__init__") else rel
        mods[name] = p
    return mods


def _iter_runtime_nodes(tree: ast.AST):
    """遍历所有运行时节点，跳过仅用于静态类型的 if TYPE_CHECKING 分支。"""
    stack = list(ast.iter_child_nodes(tree))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.If):
            test = node.test
            if (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
                isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
            ):
                stack.extend(node.orelse)
                continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _build_import_graph(mods: dict[str, Path]) -> dict[str, set[str]]:
    edges: dict[str, set[str]] = defaultdict(set)
    for mod, path in mods.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        is_pkg = path.name == "__init__.py"
        pkg_parts = mod.split("/") if is_pkg else mod.split("/")[:-1]

        for node in _iter_runtime_nodes(tree):
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                up = pkg_parts[: len(pkg_parts) - (node.level - 1)]
                sub = [x for x in (node.module or "").split(".") if x]
                base_parts = up + sub
                base_mod = "/".join(base_parts)
                matched = False
                for alias in node.names:
                    cand = "/".join(base_parts + [alias.name])
                    if cand in mods and cand != mod:
                        edges[mod].add(cand)
                        matched = True
                if not matched and base_mod in mods and base_mod != mod:
                    edges[mod].add(base_mod)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and node.module.startswith("app."):
                base_mod = node.module.removeprefix("app.").replace(".", "/")
                matched = False
                for alias in node.names:
                    cand = f"{base_mod}/{alias.name}"
                    if cand in mods and cand != mod:
                        edges[mod].add(cand)
                        matched = True
                if not matched and base_mod in mods and base_mod != mod:
                    edges[mod].add(base_mod)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("app."):
                        cand = alias.name.removeprefix("app.").replace(".", "/")
                        if cand in mods and cand != mod:
                            edges[mod].add(cand)
    return edges


def test_no_circular_imports():
    """后端 app/ 内严禁存在任何运行时循环引用（包含函数内延迟导入）。"""
    mods = _collect_modules()
    edges = _build_import_graph(mods)
    cycles: set[tuple[str, ...]] = set()

    def dfs(u: str, path: list[str]) -> None:
        for v in sorted(edges[u]):
            if v in path:
                cyc = path[path.index(v):]
                i = min(range(len(cyc)), key=lambda idx: cyc[idx])
                cycles.add(tuple(cyc[i:] + cyc[:i]))
            elif len(path) < 20:
                dfs(v, path + [v])

    for m in sorted(mods):
        dfs(m, [m])

    assert not cycles, "发现模块循环引用：\n" + "\n".join(" -> ".join(c) + " -> " + c[0] for c in sorted(cycles))


def test_layer_boundaries():
    """校验 core / db / platform / api 四层底座不得反向依赖业务模块 modules/*。"""
    mods = _collect_modules()
    edges = _build_import_graph(mods)

    for m in mods:
        if m.startswith(("core/", "db/", "platform/", "api/")):
            bad = [t for t in edges[m] if t.startswith(("modules/", "middleware/"))]
            assert not bad, f"底层模块 {m} 不得反向依赖上层：{bad}"
        if m.startswith(("core/", "db/")):
            bad = [t for t in edges[m] if t.startswith(("platform/", "api/"))]
            assert not bad, f"核心/数据层 {m} 不得依赖平台或接口层：{bad}"

    # platform 内部关键边界
    assert edges["platform/hooks"] == set()
    assert edges["platform/common"] <= {"core/clock", "db/models", "platform/hooks"}
    assert edges["platform/queries"] <= {"db/models", "platform/common"}
    assert edges["platform/wecom/constants"] == set()
    assert edges["platform/wecom/client"] <= {"core/config", "core/errors", "platform/wecom/constants"}

    for m in [k for k in mods if k.startswith("platform/policies")]:
        bad = [t for t in edges[m] if t.startswith(("modules/", "platform/wecom", "api/"))]
        assert not bad, f"策略层 {m} 不得耦合外围或业务模块：{bad}"


def test_unidirectional_module_dependencies_and_public_api_only():
    """校验 9 个业务模块间的单向依赖契约：
    1. 只允许依赖 module.py 中 depends_on 声明的下游模块；
    2. 跨模块引用必须经过目标模块的 api.py，严禁直接穿透内部 services/ 或 routes.py；
    3. 模块依赖图严格无环。
    """
    from app.modules import ALL_MODULES

    declared = {spec.name: set(spec.depends_on) for spec in ALL_MODULES}
    assert set(declared) == {"org", "master", "requisition", "ledger", "recon", "erp", "disposal", "reports", "ops"}

    # 检查声明依赖无环
    visiting: set[str] = set()
    visited: set[str] = set()

    def check_dag(name: str) -> None:
        assert name not in visiting, f"业务模块声明依赖存在环：{name}"
        if name in visited:
            return
        visiting.add(name)
        for dep in declared[name]:
            assert dep in declared, f"模块 {name} 声明了未知依赖：{dep}"
            check_dag(dep)
        visiting.remove(name)
        visited.add(name)

    for m in declared:
        check_dag(m)

    mods = _collect_modules()
    edges = _build_import_graph(mods)
    violations: list[str] = []
    for src, tgts in sorted(edges.items()):
        if not src.startswith("modules/"):
            continue
        src_parts = src.split("/")
        if len(src_parts) < 2:
            continue
        src_domain = src_parts[1]
        for tgt in sorted(tgts):
            if not tgt.startswith("modules/"):
                continue
            tgt_parts = tgt.split("/")
            if len(tgt_parts) < 2:
                continue
            tgt_domain = tgt_parts[1]
            if tgt_domain == src_domain:
                continue
            if tgt_domain not in declared[src_domain]:
                violations.append(f"{src} -> {tgt}（{src_domain} 未声明依赖 {tgt_domain}）")
            elif tgt != f"modules/{tgt_domain}/api":
                violations.append(f"{src} -> {tgt}（跨模块必须经由 modules/{tgt_domain}/api.py，禁止穿透内部实现）")

    assert not violations, "发现违反业务模块单向依赖或公共接口边界：\n" + "\n".join(violations)


def test_table_write_ownership():
    """校验 23 张独立表的写入归属：每张表只允许其归属模块（或平台底座）执行新增/删除/批量写操作。"""
    import app.db.models as models_mod
    from app.db import Base
    from app.modules import ALL_MODULES

    model_to_table = {cls.__name__: cls.__tablename__ for cls in Base.__subclasses__()}
    assert set(model_to_table.values()) == set(Base.metadata.tables)

    owners: dict[str, set[str]] = {t: set(v) for t, v in NON_MODULE_TABLE_OWNERS.items()}
    for spec in ALL_MODULES:
        for t in spec.owned_tables:
            assert t not in owners, f"表 `{t}` 被多个归属方重复声明：{owners[t]} vs modules/{spec.name}"
            owners[t] = {f"modules/{spec.name}"}

    assert set(owners) == set(Base.metadata.tables), (
        f"表归属清单未覆盖全部表：缺 {set(Base.metadata.tables) - set(owners)}，多 {set(owners) - set(Base.metadata.tables)}"
    )

    def _scope_of(rel: str) -> str:
        parts = rel.split("/")
        if parts[0] == "modules" and len(parts) >= 2:
            return f"modules/{parts[1]}"
        return parts[0]

    violations: list[str] = []
    for py in sorted(APP_ROOT.rglob("*.py")):
        rel = py.relative_to(APP_ROOT).as_posix()
        if rel == "db/models.py":
            continue
        scope = _scope_of(rel)
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        for node in ast.walk(tree):
            written_table = None
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in model_to_table:
                    written_table = model_to_table[node.func.id]
                elif node.func.id in ("delete", "update", "insert", "sql_delete") and node.args:
                    if isinstance(node.args[0], ast.Name) and node.args[0].id in model_to_table:
                        written_table = model_to_table[node.args[0].id]
            if written_table is None:
                continue
            if rel == "db/seed.py" and written_table in BOOTSTRAP_SEED_TABLES:
                continue
            if scope not in owners[written_table]:
                violations.append(
                    f"{rel}:{node.lineno} 越界写入表 `{written_table}`（归属：{sorted(owners[written_table])}，实际：{scope}）"
                )

    assert not violations, "发现违反表写入归属边界：\n" + "\n".join(violations)


def test_consolidated_schema_table_count_and_no_legacy_columns():
    """校验数据表精简结果（22 张核心表）且已移除历史废弃列。"""
    import app.db.models  # noqa: F401
    from app.db import Base

    tables = set(Base.metadata.tables)
    expected = {
        "users", "delegate", "project", "material", "location", "dict_item", "seq",
        "requisition", "req_item", "erp_doc", "erp_line", "ledger_line", "material_code",
        "event", "doc_alloc", "doc_recon", "todo", "photo",
        "audit_log", "sys_setting", "history_line", "wecom_member",
    }
    assert tables == expected
    assert len(tables) == 22

    assert not ({"must_change_pw", "failed_logins", "locked_until"} & set(Base.metadata.tables["users"].columns.keys()))
    assert "customer_code" not in Base.metadata.tables["project"].columns.keys()
    assert "customer_code" in Base.metadata.tables["requisition"].columns.keys()
    assert not ({"urgent", "urgent_note"} & set(Base.metadata.tables["requisition"].columns.keys()))
    assert not (
        {"urgent", "urgent_deadline", "urgent_resolved", "urgent_overdue"}
        & set(Base.metadata.tables["ledger_line"].columns.keys())
    )
    assert not (
        {"posted", "posted_by", "posted_at", "ref_doc_no", "finance_approved", "finance_by"}
        & set(Base.metadata.tables["erp_doc"].columns.keys())
    )
    assert "ref_line_no" not in Base.metadata.tables["erp_line"].columns.keys()


def test_no_foreign_keys_and_no_runtime_schema_alter():
    """校验所有表均无数据库物理外键、无跨模块 ORM 关联、无运行时/脚本 ALTER 补列或绕过 V1__init.sql 建表，也不使用隐式单参 join。"""
    from sqlalchemy import ForeignKeyConstraint, inspect as sa_inspect
    import app.db.models  # noqa: F401
    from app.db import Base
    from app.modules import ALL_MODULES

    fk_tables = {
        t.name: [str(fk) for fk in t.foreign_keys]
        for t in Base.metadata.tables.values()
        if t.foreign_keys or any(isinstance(c, ForeignKeyConstraint) for c in t.constraints)
    }
    assert not fk_tables, f"严禁使用数据库物理外键：{fk_tables}"

    # 校验 ORM relationship 仅允许在同一业务模块内部使用（且零物理外键），防止跨模块表耦合
    table_owners: dict[str, set[str]] = {t: set(v) for t, v in NON_MODULE_TABLE_OWNERS.items()}
    for spec in ALL_MODULES:
        for t in spec.owned_tables:
            table_owners[t] = {f"modules/{spec.name}"}
    for cls in Base.__subclasses__():
        src_tbl = cls.__tablename__
        for rel in sa_inspect(cls).relationships:
            tgt_tbl = rel.mapper.local_table.name
            assert table_owners[src_tbl] == table_owners[tgt_tbl], (
                f"模型 {cls.__name__}.{rel.key} 存在跨模块 ORM 关联：`{src_tbl}`({table_owners[src_tbl]})"
                f" -> `{tgt_tbl}`({table_owners[tgt_tbl]})"
            )

    forbidden_ddl_pat = re.compile(
        r"\b(?:alter\s+table|add\s+column|modify\s+column|change\s+column|drop\s+column)\b",
        re.IGNORECASE,
    )
    scan_dirs = [APP_ROOT, REPO_ROOT / "backend" / "scripts", REPO_ROOT / "devtools"]
    py_files = sorted(p for d in scan_dirs if d.is_dir() for p in d.rglob("*.py"))

    for py in py_files:
        is_app_file = APP_ROOT in py.parents
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        docstring_nodes: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                    docstring_nodes.add(id(node.body[0].value))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "upgrade_schema":
                raise AssertionError(f"{py} 不允许定义运行时补列函数 upgrade_schema")
            if isinstance(node, ast.ImportFrom):
                if py.name == "models.py":
                    assert not ({"ForeignKey", "ForeignKeyConstraint"} & {a.name for a in node.names}), (
                        "models.py 不允许导入 ForeignKey / ForeignKeyConstraint"
                    )
                if node.module and node.module.split(".")[0] == "alembic":
                    raise AssertionError(f"{py} 不允许引入增量迁移框架 alembic")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] == "alembic":
                        raise AssertionError(f"{py} 不允许引入增量迁移框架 alembic")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "create_all"
            ):
                raise AssertionError(f"{py}:{node.lineno} 禁止调用 create_all 绕过 V1__init.sql 建表")
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstring_nodes:
                assert forbidden_ddl_pat.search(node.value) is None, (
                    f"{py} 包含禁止的后置改表/补列 DDL 语句：{node.value!r}"
                )
            if (
                is_app_file
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("join", "outerjoin")
                and len(node.args) == 1
                and not node.keywords
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id[:1].isupper()
            ):
                raise AssertionError(
                    f"{py}:{node.lineno} 无外键模式下禁止使用隐式 .{node.func.attr}({node.args[0].id})，请显式传入 ON 条件"
                )


def _norm_model_type(col) -> str:
    from sqlalchemy.dialects import mysql

    compiled = col.type.compile(dialect=mysql.dialect()).upper()
    compiled = re.sub(r"\s+", " ", compiled).strip()
    if compiled == "INTEGER":
        return "INT"
    if compiled == "BOOL":
        return "TINYINT(1)"
    compiled = re.sub(r"^NUMERIC\((\d+),\s*(\d+)\)$", r"DECIMAL(\1, \2)", compiled)
    return compiled


def _norm_model_default(col) -> str | None:
    from app.db.schema import _norm_default

    if col.default is None or callable(col.default.arg):
        return None
    arg = col.default.arg
    if isinstance(arg, bool):
        return "1" if arg else "0"
    return _norm_default(arg)


def test_standalone_schema_sql_matches_models():
    """校验全仓仅存在唯一建表脚本 V1__init.sql 与同步镜像 deploy/schema.sql（禁止任何补丁 SQL），
    且 UTF-8 + LF 字节级一致、无外键、无分表、无后置补列、与 models.py 严格一致。
    """
    from sqlalchemy import UniqueConstraint
    import app.db.models  # noqa: F401
    from app.db import Base
    from app.db.schema import INIT_SQL_PATH, load_init_table_defaults

    # 1. 全仓 SQL 文件白名单守卫：杜绝 V2__*.sql / patch_*.sql / alter_*.sql 等增量补列脚本
    skip_parts = {".git", ".venv", "node_modules", "dist", "data", ".pytest_cache", "__pycache__"}
    found_sql = sorted(
        p.relative_to(REPO_ROOT).as_posix()
        for p in REPO_ROOT.rglob("*.sql")
        if not (set(p.relative_to(REPO_ROOT).parts) & skip_parts)
    )
    expected_sql = ["backend/app/db/migration/V1__init.sql", "deploy/schema.sql"]
    assert found_sql == expected_sql, (
        f"全仓仅允许存在唯一建表源及其部署镜像 {expected_sql}，禁止新增补丁/迁移 SQL 文件；实际发现：{found_sql}"
    )

    deploy_sql_path = REPO_ROOT / "deploy" / "schema.sql"
    assert INIT_SQL_PATH.is_file(), f"缺少唯一建表脚本：{INIT_SQL_PATH}"
    assert deploy_sql_path.is_file(), f"缺少部署建表脚本：{deploy_sql_path}"

    raw_bytes = INIT_SQL_PATH.read_bytes()
    assert b"\r" not in raw_bytes, "V1__init.sql 必须使用 LF 换行符（禁止 CRLF）"
    assert deploy_sql_path.read_bytes() == raw_bytes, (
        "deploy/schema.sql 与 backend/app/db/migration/V1__init.sql 字节不一致（含换行符），请运行 python devtools/sync_schema_sql.py"
    )
    raw_sql = raw_bytes.decode("utf-8")

    exec_sql = "\n".join(line for line in raw_sql.splitlines() if not line.lstrip().startswith("--"))

    for forbidden in (
        "FOREIGN KEY",
        "REFERENCES",
        "ALTER TABLE",
        "ADD COLUMN",
        "MODIFY COLUMN",
        "CHANGE COLUMN",
        "DROP COLUMN",
        "PARTITION BY",
        "CREATE INDEX",
        "CREATE UNIQUE INDEX",
        "CREATE VIEW",
        "CREATE TRIGGER",
        "CREATE PROCEDURE",
        "CREATE FUNCTION",
    ):
        assert re.search(rf"\b{forbidden}\b", exec_sql, re.IGNORECASE) is None, (
            f"V1__init.sql 不允许包含 {forbidden}"
        )

    # 2. 语句级白名单校验：每条可执行 SQL 只能是 SET NAMES utf8mb4 或完整的 CREATE TABLE IF NOT EXISTS ... ENGINE=InnoDB ...
    create_stmt_pat = re.compile(
        r"^CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`([a-z0-9_]+)`\s*\((.*)\)\s*"
        r"ENGINE=InnoDB\s+DEFAULT\s+CHARSET=utf8mb4\s+COLLATE=utf8mb4_0900_ai_ci\s+COMMENT='[^']+'$",
        flags=re.IGNORECASE | re.DOTALL,
    )
    sql_tables: dict[str, str] = {}
    for raw_stmt in exec_sql.split(";"):
        stmt = raw_stmt.strip()
        if not stmt:
            continue
        if re.fullmatch(r"SET\s+NAMES\s+utf8mb4", stmt, flags=re.IGNORECASE):
            continue
        m_tbl = create_stmt_pat.match(stmt)
        assert m_tbl, f"V1__init.sql 包含非标准独立建表语句：{stmt[:120]!r}"
        tname = m_tbl.group(1)
        assert tname not in sql_tables, f"V1__init.sql 重复定义表 `{tname}`"
        sql_tables[tname] = m_tbl.group(2)

    assert set(sql_tables) == set(Base.metadata.tables), (
        f"V1__init.sql 表集合与 models.py 不一致："
        f"缺少 {set(Base.metadata.tables) - set(sql_tables)}，多余 {set(sql_tables) - set(Base.metadata.tables)}"
    )

    sql_table_defaults = load_init_table_defaults(INIT_SQL_PATH)

    for tbl_name, table in Base.metadata.tables.items():
        body = sql_tables[tbl_name]
        sql_cols: list[tuple[str, str, bool]] = []
        sql_pk: tuple[str, ...] = ()
        sql_uniques: set[tuple[str, ...]] = set()
        sql_indexes: set[tuple[str, ...]] = set()

        for raw_line in body.splitlines():
            line = raw_line.strip().rstrip(",")
            if not line:
                continue
            m_pk = re.match(r"^PRIMARY\s+KEY\s*\((.+)\)$", line, re.IGNORECASE)
            if m_pk:
                sql_pk = tuple(re.findall(r"`([a-z0-9_]+)`", m_pk.group(1)))
                continue
            m_uk = re.match(r"^UNIQUE\s+KEY\s+`[a-z0-9_]+`\s*\((.+)\)$", line, re.IGNORECASE)
            if m_uk:
                sql_uniques.add(tuple(re.findall(r"`([a-z0-9_]+)`", m_uk.group(1))))
                continue
            m_k = re.match(r"^KEY\s+`[a-z0-9_]+`\s*\((.+)\)$", line, re.IGNORECASE)
            if m_k:
                sql_indexes.add(tuple(re.findall(r"`([a-z0-9_]+)`", m_k.group(1))))
                continue
            m_col = re.match(
                r"^`([a-z0-9_]+)`\s+([A-Z0-9]+(?:\(\d+(?:,\s*\d+)?\))?)\s+(NOT\s+NULL|NULL)\b",
                line,
                re.IGNORECASE,
            )
            assert m_col, f"{tbl_name} 无法解析列定义：{line}"
            col_name = m_col.group(1)
            col_type = re.sub(r"\s+", " ", m_col.group(2).upper()).replace(",", ", ").replace(",  ", ", ")
            nullable = m_col.group(3).upper() == "NULL"
            sql_cols.append((col_name, col_type, nullable))

        model_cols = [(c.name, _norm_model_type(c), bool(c.nullable)) for c in table.columns]
        assert sql_cols == model_cols, f"表 {tbl_name} 列定义不一致：\nSQL:   {sql_cols}\nModel: {model_cols}"

        # 3. 列默认值与 models.py 标量 default 严格一致
        col_defaults = sql_table_defaults[tbl_name]
        for c in table.columns:
            want_def = _norm_model_default(c)
            have_def = col_defaults.get(c.name)
            assert have_def == want_def, (
                f"表 {tbl_name}.{c.name} 默认值不一致：V1__init.sql={have_def!r} vs models.py={want_def!r}"
            )

        model_pk = tuple(c.name for c in table.primary_key.columns)
        assert sql_pk == model_pk, f"表 {tbl_name} 主键不一致：SQL={sql_pk} Model={model_pk}"

        model_uniques = (
            {(c.name,) for c in table.columns if c.unique}
            | {tuple(c.name for c in idx.columns) for idx in table.indexes if idx.unique}
            | {tuple(c.name for c in cons.columns) for cons in table.constraints if isinstance(cons, UniqueConstraint)}
        )
        assert sql_uniques == model_uniques, f"表 {tbl_name} 唯一索引不一致：SQL={sql_uniques} Model={model_uniques}"

        model_indexes = {tuple(c.name for c in idx.columns) for idx in table.indexes if not idx.unique}
        assert sql_indexes == model_indexes, f"表 {tbl_name} 普通索引不一致：SQL={sql_indexes} Model={model_indexes}"

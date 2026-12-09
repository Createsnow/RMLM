"""架构分层与依赖守卫测试：自动防止循环引用、跨层反向引用与核心模块耦合回退。"""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1] / "app"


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
            elif len(path) < 15:
                dfs(v, path + [v])

    for m in sorted(mods):
        dfs(m, [m])

    assert not cycles, "发现模块循环引用：\n" + "\n".join(" -> ".join(c) + " -> " + c[0] for c in sorted(cycles))


def test_no_upward_imports_into_api():
    """服务层、策略层、模型层均不得反向引用 api/*。"""
    mods = _collect_modules()
    edges = _build_import_graph(mods)
    bad = [
        f"{src} -> {tgt}"
        for src, tgts in sorted(edges.items())
        for tgt in sorted(tgts)
        if tgt.startswith("api/") and not src.startswith("api/") and src != "main"
    ]
    assert not bad, "发现跨层反向引用 api/*：\n" + "\n".join(bad)


def test_core_layer_and_adapter_boundaries():
    """校验核心基础文件、独立策略层与企微适配器的最小依赖边界。"""
    mods = _collect_modules()
    edges = _build_import_graph(mods)

    # hooks 零运行时内部依赖
    assert edges["services/hooks"] == set()

    # common 不得依赖企微或任何业务域服务
    assert edges["services/common"] <= {"clock", "models", "services/hooks"}

    # queries 只依赖 models 和 common
    assert edges["services/queries"] <= {"models", "services/common"}

    # clearance 离职检查独立于企微与 API 层
    assert not any(t.startswith("services/wecom") or t.startswith("api/") for t in edges["services/clearance"])

    # policies 策略层不得反向依赖 services 或 api
    for m in [k for k in mods if k.startswith("policies")]:
        assert not any(t.startswith(("services/", "api/")) for t in edges[m]), f"{m} 不得依赖上层：{edges[m]}"

    # wecom 协议客户端只依赖 config / errors / constants
    assert edges["services/wecom/constants"] == set()
    assert edges["services/wecom/client"] <= {"config", "errors", "services/wecom/constants"}

    # wecom 适配层不得反向侵入台账/申请/对账/API 层
    forbidden_prefixes = ("services/lineops", "services/requisition", "services/ledger", "services/erp", "services/recon", "api/")
    for m in [k for k in mods if k.startswith("services/wecom")]:
        bad = [t for t in edges[m] if t.startswith(forbidden_prefixes)]
        assert not bad, f"{m} 不得耦合核心业务域：{bad}"


def test_consolidated_schema_table_count_and_no_legacy_columns():
    """校验数据表精简结果（23 张核心表）且已移除历史废弃列。"""
    import app.models  # noqa: F401
    from app.db import Base

    tables = set(Base.metadata.tables)
    expected = {
        "users", "delegate", "project", "material", "location", "dict_item", "seq",
        "requisition", "req_item", "erp_doc", "erp_line", "ledger_line", "material_code",
        "event", "doc_alloc", "scrap_batch", "recon_diff", "todo", "photo",
        "audit_log", "sys_setting", "history_line", "wecom_member",
    }
    assert tables == expected
    assert len(tables) == 23

    # 已废弃列不再存在
    assert not ({"must_change_pw", "failed_logins", "locked_until"} & set(Base.metadata.tables["users"].columns.keys()))
    assert "customer_code" not in Base.metadata.tables["project"].columns.keys()
    assert "customer_code" in Base.metadata.tables["requisition"].columns.keys()
    assert not ({"urgent", "urgent_note"} & set(Base.metadata.tables["requisition"].columns.keys()))
    assert not (
        {"urgent", "urgent_deadline", "urgent_resolved", "urgent_overdue"}
        & set(Base.metadata.tables["ledger_line"].columns.keys())
    )

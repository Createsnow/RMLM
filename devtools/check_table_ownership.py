#!/usr/bin/env python3
"""独立表归属与数据库规范检查工具：校验 23 张表写入归属、零物理外键、无 ALTER 补列与 SQL 一致性。"""
from __future__ import annotations

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tests.test_architecture import (  # noqa: E402
    test_consolidated_schema_table_count_and_no_legacy_columns,
    test_no_foreign_keys_and_no_runtime_schema_alter,
    test_standalone_schema_sql_matches_models,
    test_table_write_ownership,
)


def main() -> int:
    checks = [
        ("23 张独立表唯一写入归属", test_table_write_ownership),
        ("核心表数量与无历史废弃列", test_consolidated_schema_table_count_and_no_legacy_columns),
        ("零物理外键、无跨模块 ORM 关联、无后置补列/create_all、无隐式 join", test_no_foreign_keys_and_no_runtime_schema_alter),
        ("全仓唯一建表源（无补丁 SQL）与 V1__init.sql / deploy/schema.sql / models.py 严格一致", test_standalone_schema_sql_matches_models),
    ]
    for label, fn in checks:
        fn()
        print(f"[OK] {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

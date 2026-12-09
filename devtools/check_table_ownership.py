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
        ("零物理外键、无运行时 ALTER 补列、无隐式 join", test_no_foreign_keys_and_no_runtime_schema_alter),
        ("V1__init.sql / deploy/schema.sql / models.py 一致性", test_standalone_schema_sql_matches_models),
    ]
    for label, fn in checks:
        fn()
        print(f"[OK] {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

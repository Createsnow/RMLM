#!/usr/bin/env python3
"""独立架构检查工具：校验无循环引用、分层边界、业务模块单向依赖与跨模块仅经 api.py。"""
from __future__ import annotations

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tests.test_architecture import (  # noqa: E402
    test_layer_boundaries,
    test_no_circular_imports,
    test_unidirectional_module_dependencies_and_public_api_only,
)


def main() -> int:
    checks = [
        ("无循环引用", test_no_circular_imports),
        ("四层底座边界", test_layer_boundaries),
        ("业务模块单向依赖与 api.py 边界", test_unidirectional_module_dependencies_and_public_api_only),
    ]
    for label, fn in checks:
        fn()
        print(f"[OK] {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

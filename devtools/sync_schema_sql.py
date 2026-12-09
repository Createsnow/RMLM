#!/usr/bin/env python3
"""校验或同步唯一建表脚本 backend/app/db/migration/V1__init.sql 与 deploy/schema.sql。"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "backend" / "app" / "db" / "migration" / "V1__init.sql"
DST = REPO_ROOT / "deploy" / "schema.sql"


def main() -> int:
    parser = argparse.ArgumentParser(description="校验或同步 V1__init.sql 与 deploy/schema.sql")
    parser.add_argument("--check", action="store_true", help="仅校验两者是否完全一致，不一致则返回非零退出码")
    args = parser.parse_args()

    if not SRC.is_file():
        print(f"[FAIL] 缺少源建表脚本：{SRC}", file=sys.stderr)
        return 1
    src_text = SRC.read_text(encoding="utf-8")
    if args.check:
        if not DST.is_file() or DST.read_text(encoding="utf-8") != src_text:
            print(f"[FAIL] {DST} 与 {SRC} 不一致，请运行 python devtools/sync_schema_sql.py 同步", file=sys.stderr)
            return 1
        print("[OK] V1__init.sql 与 deploy/schema.sql 完全一致")
        return 0

    DST.parent.mkdir(parents=True, exist_ok=True)
    DST.write_text(src_text, encoding="utf-8")
    print(f"[OK] 已将 {SRC} 同步至 {DST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

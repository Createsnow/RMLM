#!/usr/bin/env python3
"""校验或同步唯一建表脚本 backend/app/db/migration/V1__init.sql 与 deploy/schema.sql（UTF-8 + LF 字节级一致）。"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "backend" / "app" / "db" / "migration" / "V1__init.sql"
DST = REPO_ROOT / "deploy" / "schema.sql"


def main() -> int:
    parser = argparse.ArgumentParser(description="校验或同步 V1__init.sql 与 deploy/schema.sql")
    parser.add_argument("--check", action="store_true", help="仅校验两者是否字节级完全一致（UTF-8 + LF），不一致则返回非零退出码")
    args = parser.parse_args()

    if not SRC.is_file():
        print(f"[FAIL] 缺少源建表脚本：{SRC}", file=sys.stderr)
        return 1
    src_bytes = SRC.read_bytes()
    if args.check:
        if b"\r" in src_bytes:
            print(f"[FAIL] {SRC} 包含 CRLF 换行符，请统一为 LF（可运行 python devtools/sync_schema_sql.py 修正）", file=sys.stderr)
            return 1
        if not DST.is_file() or DST.read_bytes() != src_bytes:
            print(f"[FAIL] {DST} 与 {SRC} 不一致（含换行符差异），请运行 python devtools/sync_schema_sql.py 同步", file=sys.stderr)
            return 1
        print("[OK] V1__init.sql 与 deploy/schema.sql 字节级完全一致（UTF-8 + LF）")
        return 0

    normalized = src_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if normalized != src_bytes:
        SRC.write_bytes(normalized)
    DST.parent.mkdir(parents=True, exist_ok=True)
    DST.write_bytes(normalized)
    print(f"[OK] 已将 {SRC}（UTF-8 + LF）同步至 {DST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

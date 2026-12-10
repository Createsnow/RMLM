#!/usr/bin/env python3
"""按唯一建表脚本 V1__init.sql 重建本地开发/测试数据库，并执行严格表结构校验。"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import inspect, text  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.db.schema import ensure_schema  # noqa: E402
from app.db.seed import seed_initial_data  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="清空并按 V1__init.sql 重建开发/测试库")
    parser.add_argument("--url", default="", help="可选数据库连接串（默认使用当前环境变量配置的数据库）")
    parser.add_argument("--seed", action="store_true", help="重建后写入基础字典与初始管理员账号")
    parser.add_argument("--force", action="store_true", help="允许对名称不含 test/dev 的数据库执行重建（慎用）")
    args = parser.parse_args()

    if args.url:
        dbmod.rebind(args.url)
    target = str(dbmod.engine.url)
    if not args.force and not any(tok in target.lower() for tok in ("test", "dev", "sqlite")):
        print(f"[ABORT] 目标数据库 {dbmod.engine.url.render_as_string(hide_password=True)} 看起来不像开发/测试库；如确认重建请加 --force", file=sys.stderr)
        return 2

    with dbmod.engine.begin() as conn:
        insp = inspect(conn)
        for vname in insp.get_view_names():
            conn.execute(text(f"DROP VIEW IF EXISTS `{vname}`"))
        for name in insp.get_table_names():
            if not name.startswith("sqlite_"):
                conn.execute(text(f"DROP TABLE IF EXISTS `{name}`"))
    ensure_schema(dbmod.engine)
    if args.seed:
        seed_initial_data()
    print(f"[OK] 已按 V1__init.sql 重建并校验通过全部 {len(dbmod.Base.metadata.tables)} 张独立表")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

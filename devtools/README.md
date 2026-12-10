# RMLM 开发与运维辅助工具（devtools）

本目录仅用于本地开发、架构巡检、联调与 CI 检查，不随 `Dockerfile` 打入生产镜像。

| 脚本 | 用途 | 示例 |
|---|---|---|
| `check_module_deps.py` | 校验无循环引用、底座不反向依赖业务模块、9 个业务模块单向依赖与跨模块仅经 `api.py` | `python devtools/check_module_deps.py` |
| `check_table_ownership.py` | 校验 23 张独立表的唯一写入归属、零物理外键、无跨模块 ORM 关联、无后置补列/补丁 SQL 与全仓单 SQL 源一致性 | `python devtools/check_table_ownership.py` |
| `sync_schema_sql.py` | 校验或同步 `backend/app/db/migration/V1__init.sql` 与 `deploy/schema.sql`（UTF-8 + LF 字节级一致） | `python devtools/sync_schema_sql.py --check` |
| `rebuild_db.py` | 按唯一建表脚本 `V1__init.sql` 重建本地开发/测试库并执行严格表结构复核 | `python devtools/rebuild_db.py --url sqlite:///./tmp.db` |

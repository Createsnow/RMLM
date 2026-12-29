# 研发物料生命周期管理系统 · 开发与运维辅助工具（devtools）

本目录仅用于本地开发、架构巡检、联调与 CI 检查，不随 `Dockerfile` 打入生产镜像。

| 脚本 | 用途 | 示例 |
|---|---|---|
| `check_module_deps.py` | 校验无循环引用、底座不反向依赖业务模块、9 个业务模块单向依赖与跨模块仅经 `api.py` | `python devtools/check_module_deps.py` |
| `check_table_ownership.py` | 校验 22 张独立表的写入归属、物理外键与跨模块 ORM 关联限制，检查唯一建表脚本与模型一致且没有后置补列 | `python devtools/check_table_ownership.py` |

## 开发与测试库

开发库由运维人员[在 MySQL 上手动清空并重建](../docs/运维手册.md#开发环境手动清库与重建)。服务启动时按 [V1__init.sql](../backend/app/db/migration/V1__init.sql) 在空库建齐全部表和索引。非空库结构不符时服务拒绝启动。

运行 [pytest](../README.md#测试) 前，核实 `RMLM_DATABASE_URL` 指向独立测试库。测试会清空该库，不得用作开发库重建工具。

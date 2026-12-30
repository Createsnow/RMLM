# 研发物料生命周期管理系统

领料申请（修改重提、撤回、复制） → 主审、有效代理或超时升级人审核 → 领料对账员接单与 ERP 出库（可退单、错绑撤绑） → 签收 → 使用、损耗、拆分 → 暂存、外出、转交 → 退库、报废与实物确认 → 领料对账员确认对账 → 关账复核员逐单关账 → 月末总关账。

领料申请优先由使用人的直属上级主审，续期和改归还日按当前持有人分派。主管代提交时沿汇报链跳过本人。没有合适上级时，系统依次从审核人、系统管理员中选一人主审。所有岗位均禁止自审，找不到独立审核人时需先配置人员。领料申请满 4 小时提醒主审和有效代理人，满 24 小时可增加一名升级审核人。续期和改归还日不增加升级审核人。

当前权限按五个标准岗位及实际汇报关系确定，详见[角色权限矩阵](docs/角色权限矩阵.docx)。人员调岗、停用或进入离职清零后，系统按当前资格重新分派未结事项，历史经手记录保留。失效接单保留原锁并暂停自动配单，由系统管理员核对金蝶开单和剩余数量后接管。

领料对账员、关账复核员和系统管理员可发起冲销。复核待办发给发起人以外、在岗且具有关账复核权限（`recon:close`）的人员。任何人都不能复核自己发起的冲销。

- 后端：Python 3.13 + FastAPI + SQLAlchemy + **MySQL 8**（不依赖 Redis；定时任务进程内运行，多实例用 MySQL 命名锁防重）
- 前端：Vue 3 + Element Plus，一个网站，电脑和手机都能用：按屏幕宽度自动进电脑界面或手机界面（`/m`），两边可切换
- **金蝶云星空只读同步**。物料档案通过 WebAPI 每天增量同步，也可手动同步。默认拉取同步窗口内的全部其他出库单（`LL`）和其他入库单（`TL`），保留未审核和作废状态。可用 `K3_LL_BILL_TYPES`、`K3_TL_BILL_TYPES`、`K3_IN_ONLY_LINKED_LL` 限制自动同步范围。「金蝶单据 → 自动同步设置」支持 15 分钟至 24 小时间隔，默认每 15 分钟增量同步，首次默认拉取最近 3 个月。A 转 B 单（`AB`）支持手工录入或 Excel 导入。项目档案暂用 Excel 导入。
- **申请与出库**。申请审核通过后，领料对账员先接单，再到金蝶开单并备注申请号。系统按申请号查找候选，唯一匹配且该明细的候选合计不超量时自动绑定。手工配单只核对物料编码和数量，可分批、跨单补齐，每项累计不得超过申请量。金蝶审核通过、未作废且物料编码和数量与配单时一致后，使用人才能签收。
- **对账与关账范围**。出库单（`LL` / `AB`）至少一行通过未作废的一级领用行关联到实际存在的领料申请，才纳入整单核对。关联退库单随出库单核对。整单未绑定的出库单和未关联的退库单保留在「金蝶单据」，不计入对账异常，也不阻止月结。操作步骤见[操作手册](docs/操作手册.docx)。
- 企业微信：手机端在企微工作台打开、网页授权免密登录；每天或手动按设置同步目录，另行核对所有启用且已绑定企微的账号。同步不自动建号，也不按姓名自动绑定。管理员为已有账号做「身份核对」，新账号可「从企微开通」。待办默认发送应用消息卡，可在「企微推送」开启企微原生待办确认弹窗，站内办结后自动销项。未配置企微时自动退回账号密码登录 + 站内待办
- 仓储系统：实物条码由仓储统一赋码，签收时扫仓储条码绑定领用行（一个码一条行），拆分时向仓储申请新码，接口见 [docs/仓储接口规范.md](docs/仓储接口规范.md)。未配置时本系统发 RM 临时码（仅供开发、测试、演示）。扫码支持 PDA 扫码枪（键盘输入）和手机摄像头

- 旧台账：一次导入为只读**历史台账**（基础数据 → 历史台账；业务蓝图称"历史基线"），只用于查询与总量核对，不进台账、不参与对账与考核
- 双轨并行期：对账与报表 → 统计报表 → 双轨抽查，每周抽 20 单与旧表比对，连续两周一致率 ≥ 95% 可进入收口

设计说明与已确认的业务规则见 [docs/系统方案.md](docs/系统方案.md)，业务逻辑与改动记录见 [docs/业务逻辑梳理.md](docs/业务逻辑梳理.md)，功能模块划分与界面用语见 [docs/术语表.md](docs/术语表.md)，历史七岗架构与流程图见 [docs/RMLM 总体架构.html](docs/RMLM%20总体架构.html)（一期不对接仓储版本见 [docs/RMLM 一期业务主流程（不对接仓储）.html](docs/RMLM%20一期业务主流程（不对接仓储）.html)）；Docker Compose 部署与日常运维（部署步骤、启停、定时任务、外部接口、巡检、备份恢复、升级回退、故障处理）见 [docs/运维手册.md](docs/运维手册.md)。

## 目录

```
backend/
  app/
    main.py         应用装配入口（注册中间件、健康检查、9 个业务模块与前端静态托管）
    core/           配置、错误码、时钟、安全鉴权、默认字典、进程内调度器
    db/             MySQL 连接池、22 张无外键表模型、唯一建表脚本（migration/V1__init.sql）、空库初始化与结构校验、种子数据
    middleware/     X-Request-ID 追踪与写操作审计留痕
    schemas/        公共 Pydantic 请求体
    api/            公共依赖、健康探针（/api/health、/health/live、/health/ready）、序列化原语
    platform/       模块注册器、领域钩子、命名锁、权限策略、公共工具与外部客户端（金蝶/企微/仓储/照片）
    modules/        9 个单向依赖业务模块（org / master / requisition / ledger / recon / erp / disposal / reports / ops）
  scripts/          演示数据脚本（demo_seed.py）
  tests/            pytest 单元、集成与架构/表归属/建表守卫测试
frontend/           Vue 3 前端（src/modules 模块菜单、src/i18n 简中/英/越三语、scripts/i18n.mjs 词条生成与校验）
devtools/           本地与 CI 辅助工具（模块依赖检查、表归属与建表脚本校验，不随镜像部署）
docs/               文档导航（docs/README.md）、系统方案、术语表、仓储接口规范、总体架构图、运维手册
deploy/
  backup.sh         Docker 部署的每日备份脚本
.github/workflows/  ci.yml（模块依赖方向、表归属、单一 SQL 与模型一致性、MySQL 8 pytest、前端多语言检查与构建）
Dockerfile          api 镜像（内置 app/db/migration/V1__init.sql）
docker-compose.yml  api + web（数据库用公司 MySQL 8，不随附）
.env.example        配置模板：本机运行与 Docker 部署共用一份 .env
```

## 数据库初始化

RMLM 仓库只保留 [backend/app/db/migration/V1__init.sql](backend/app/db/migration/V1__init.sql)。共 **22 张独立表、273 列**，每张表在一条 `CREATE TABLE` 内定义全部字段、主键、唯一约束和索引。禁止另设补丁 SQL 或启动时用 `ALTER TABLE` 补列。

- **开发环境重建**按[运维手册](docs/运维手册.md#开发环境手动清库与重建)停服，由运维人员在 MySQL 上手动删除并新建同名独立开发库，再启动服务。清库会删除全部数据，包括已导入的历史台账。普通重启、重新构建镜像和 `python start.py rebuild` 都不会清库。
- **空库启动**时，服务自动建齐所有表、字段和索引，校验通过后写入默认字典和初始管理员。历史台账表为空，可重新导入。
- **非空库启动**时，服务先校验结构。缺表、缺列、多余对象或其他结构不符均拒绝启动，不自动修补。启动不再转换旧岗位或旧字典，也不补派旧版冲销待办。需要保留数据时，按[升级与回退](docs/运维手册.md#八升级与回退)处理。

## 部署（Docker）

完整的分步部署与运维说明见 [docs/运维手册.md](docs/运维手册.md)，下面是快速版。

两个容器：**web**（nginx，对外提供页面，并把 `/api` 转发给 api）和 **api**（FastAPI，不对宿主机开放端口）。数据库用公司已有的 MySQL 8，不在 Docker 里。

在仓库根目录：

```bash
cp .env.example .env        # 按下面的清单修改
```
```bash
docker compose up -d --build
```

`.env` 上线前至少改这几项：

- `DB_HOST` 等数据库连接填写公司 MySQL 服务器的 IP 或域名（容器内的 127.0.0.1 指向容器本身）。请提前建好 utf8mb4 数据库，按[数据库初始化](#数据库初始化)选择首次建表方式。
- `RMLM_JWT_SECRET`（至少 16 位随机字符）、`RMLM_ADMIN_PASSWORD`。
- 金蝶 `K3_*`、企微 `WECOM_*`、`RMLM_PUBLIC_URL`、仓储 `WMS_*` 按需填写。

访问 `http://服务器:8000`（端口改 `.env` 的 `WEB_PORT`），用初始化时设置的管理员账号登录。默认可在左侧栏左下角的当前账号菜单里点“修改密码”。也可以[通过 .env 同步管理员密码](docs/运维手册.md#通过-env-同步管理员密码)。生产环境请在前面加一层 HTTPS 反向代理（手机摄像头扫码、企微网页授权都需要 HTTPS）。

常用命令（都在仓库根目录执行）：

| 操作 | 命令 |
|---|---|
| 更新代码后重新部署 | `git pull` 后 `docker compose up -d --build` |
| 看状态 / 健康检查 | `docker compose ps`（api 的 `/health/ready` 会检查数据库连接） |
| 看日志 | `docker compose logs -f api` |
| 停止 | `docker compose down`（数据在数据卷里，不会删除） |
| 写入演示数据 | `docker compose exec api python -m scripts.demo_seed` |

容器日志按 `LOG_MAX_SIZE` × `LOG_MAX_FILE` 轮转；后端进程数 `RMLM_WORKERS`；国内服务器构建慢时设 `NPM_REGISTRY` / `PIP_INDEX_URL` 镜像源。

**网络要求**：服务器要同时满足两头——能访问金蝶内网地址（读物料），又能通过企业已备案的 HTTPS 域名被企微访问（`RMLM_PUBLIC_URL`，需在企微后台设为可信域名）。常见做法是应用部署在内网，由 DMZ 反向代理对外。

上线前在「系统管理 → 账号权限」中手工建号或从企微目录开通账号，配置直属上级。系统支持一人多岗、一岗多人。全员默认具备申请人 `USER` 岗位，按职责增配审核人 `APPROVER`、领料对账员 `KEEPER`、关账复核员 `FINANCE` 或系统管理员 `ADMIN`。在「基础数据 → 基础资料」中导入项目、物料（含单价）、库位和报废箱。

**备份**：`deploy/backup.sh` 每日备份数据库和照片（直连公司 MySQL 导出，连接参数取自运行中的 api 容器；公司 MySQL 已统一备份时用 `SKIP_DB=1` 只备份照片）。照片永久保存，务必纳入备份。

## 本地一键启动

前提：已安装 Python 3.11+、Node.js 18+，有可连接的 MySQL 8，并已建好库（默认本机、库名 `rmlm`、账号 `rmlm`，在 `.env` 的 `DB_HOST` 等项里改）。

在仓库根目录运行（Windows、macOS、Linux 命令相同；Mac/Linux 上 `python` 可能叫 `python3`）：

```bash
python start.py            # 一键启动
```
```bash
python start.py rebuild    # 改了前端代码后：重建前端再启动
```

按 **Ctrl+C** 停止（后台运行时用 `kill <进程号>`）：会等正在处理的请求结束，最多约 15 秒。

`start.py` 只用 Python 标准库，会自动完成：
- 首次运行时从 `.env.example` 生成 `.env`；
- 创建 Python 虚拟环境 `backend/.venv`，按需安装后端依赖（`requirements.txt` 变了才重装）；
- 前端还没构建、或指定了 `rebuild` 时，安装前端依赖并构建（`package-lock.json` 变了才重装）；
- 检查数据库能否连上、端口是否被占用，有问题给出中文提示；
- 启动服务。启动后访问 `http://localhost:8000`，手机在同一局域网内用 `http://电脑IP:8000` 访问。

数据库（`DB_*`）、金蝶连接（`K3_*`）、管理员账号等都在 `.env` 里改。

可选：写入演示数据（虚构人员，密码 `Demo@1234`）：

```bash
cd backend && .venv/bin/python -m scripts.demo_seed        # Windows：.venv\Scripts\python -m scripts.demo_seed
```

### 前端热更新开发（可选）

需要边改边看效果时，先用上面的脚本启动后端，再另开一个终端：

```bash
cd frontend && npm run dev            # http://localhost:5173，/api 自动代理到 8000
```

## 测试

测试会删除目标库中的表和视图。请先核对 `RMLM_DATABASE_URL`，仅使用独立测试库，勿指向开发或业务库。

```bash
cd backend
.venv/bin/pip install -r requirements-dev.txt
# 使用独立测试库 rmlm_test（会清空）
RMLM_DATABASE_URL="mysql+pymysql://rmlm:密码@127.0.0.1:3306/rmlm_test?charset=utf8mb4" .venv/bin/python -m pytest -q
```

## 环境变量

| 变量 | 说明 | 默认 |
|---|---|---|
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | MySQL 连接（分项填写，密码可含特殊字符） | 127.0.0.1 / 3306 / rmlm / rmlm / rmlm_dev |
| `RMLM_DATABASE_URL` | 完整 MySQL 连接串；设置后优先于上面的 `DB_*` | 空 |
| `RMLM_JWT_SECRET` | 登录令牌签名密钥：至少 16 位随机字符；为空、仍是示例值或过短时**拒绝启动**（本地 `start.py` 会自动生成） | 无 |
| `RMLM_JWT_HOURS` | 登录有效期（小时） | 12 |
| `RMLM_STRICT_SOD` | 设为 1 时系统管理员也不能为本人解冻。无论开关如何设置，任何人都不能复核自己发起的冲销 | 0 |
| `RMLM_PHOTO_DIR` | 照片目录（永久保存） | `./data/photos` |
| `RMLM_PHOTO_MAX_KB` | 照片压缩目标大小 | 300 |
| `RMLM_WATERMARK_FONT` | 照片水印的中文字体文件 | 空：依次找 Linux 文泉驿、Windows 微软雅黑 / 黑体、Mac 苹方 / 黑体 |
| `RMLM_SCHEDULER` | 是否启动定时任务（1/0） | 1 |
| `RMLM_ADMIN_USER` / `RMLM_ADMIN_PASSWORD` | 空库初始化的管理员账号和密码，也用于下方的密码同步 | admin / admin123 |
| `RMLM_ADMIN_PASSWORD_SYNC` | 设为 `1` 后，每次后端启动时用配置的密码同步同名的已启用管理员。密码变化时该账号须重新登录 | 0 |
| `RMLM_PUBLIC_URL` | 对外访问地址（企微消息链接、网页授权回调） | 空 |
| `K3_SERVER_URL` / `K3_ACCT_ID` / `K3_USERNAME` / `K3_APP_ID` / `K3_APP_SECRET` | 金蝶云星空 WebAPI（只读）。五项都填才启用物料同步 | 空 |
| `K3_LCID` / `K3_USE_ORG` | 语言（2052 简体中文）/ 同步哪个组织的物料和单据（物料按使用组织，单据按库存组织） | 2052 / 100 |
| `K3_LL_BILL_TYPES` | 限制自动同步的其他出库单类型（名称或编码，逗号分隔）。漏绑提醒按本地保存的类型名称匹配，未配置时用研发测试其他出库单、客供领料其他出库单作为类型线索 | 空，自动同步不限类型 |
| `K3_SYNC_START_DATE` / `K3_SYNC_START_MONTHS` | 领料单首次同步（及手动全量同步）的起始日期：只拉修改日期在此之后的单据；固定日期优先，不填为今天往前 N 个月。之后按网页设置的间隔增量（默认每 15 分钟） | 空 / 3 |
| `K3_LOGIN_TIMEOUT` / `K3_QUERY_TIMEOUT` / `K3_VIEW_TIMEOUT` | 金蝶登录 / 查询 / 查看单据超时（秒）；旧的 `K3_TIMEOUT` 仍可用，作查询超时默认值 | 30 / 120 / 60 |
| `K3_PAGE_RETRIES` / `K3_PAGE_RETRY_SECONDS` | 金蝶分页查询失败（超时、断连、5xx）重试次数 / 间隔（秒） | 3 / 10 |
| `WECOM_CORP_ID` / `WECOM_AGENT_ID` / `WECOM_SECRET` | 企业微信自建应用。三项都填才启用企微登录和推送 | 空 |
| `WECOM_CONTACT_SECRET` | 通讯录同步 Secret（只读，一般留空即可，直接用应用 Secret 同步应用可见范围内的部门与成员目录） | 空 |
| `WECOM_SYNC_DEPTS` / `WECOM_SYNC_TAGS` | 可选部门 ID / 标签 ID（逗号分隔）。成员目录优先采用网页选定的部门，未选时采用这两项，都留空时采用应用可见范围 | 空 / 空 |
| `WECOM_EMP_NO_ATTR` | 企微扩展属性（`extattr`）中存放工号的字段名（逗号分隔；留空自动匹配“工号 / 员工工号 / 员工编号 / 编号”等） | 空 |
| `WMS_BASE_URL` / `WMS_TOKEN` | 仓储系统接口地址 / 令牌。两项都填才启用（签收扫仓储条码、拆分向仓储申请新码） | 空 |
| `WMS_TIMEOUT` | 调用仓储接口的超时（秒） | 10 |

金蝶、企微、仓储的密钥只写在 `.env`，不要提交到仓库，也不要写进代码或脚本。

## 外部接口上线步骤

1. **金蝶**：金蝶管理员建第三方应用（只给物料等基础资料的查看权限），把账套 ID、用户名、AppID、AppSecret 填进 `.env`；重启后在"基础资料 → 物料"点"从金蝶同步 → 全量"，之后每天自动增量。
2. **企业微信**：建自建应用（可见范围须设为**全员可见/含根部门**，以满足企微原生待办接口权限要求），应用主页填 `{RMLM_PUBLIC_URL}/`（企微只是入口：点开就是 RMLM 网页并免密登录，手机企微、电脑版企微都可用，系统按屏幕自动选界面），网页授权与 JS-SDK 可信域名填 `RMLM_PUBLIC_URL` 的域名，企业可信 IP 填服务器出口 IP；把企业 ID、AgentId、应用 Secret 填进 `.env`。
3. 管理员在「系统管理 → 账号权限」先确认备用管理账号可以独立登录，再同步部门树、设置成员目录范围。已有账号在「身份核对」核实工号、部门和企微 UserID，确认后仅写入绑定关系。新账号可手工新建，也可从企微目录单人或批量开通。「同步记录」分别展示目录更新和账号核对结果。详见[企业微信账号管理](docs/运维手册.md#企业微信)。
4. **仓储系统**：把 [docs/仓储接口规范.md](docs/仓储接口规范.md) 交给仓储系统实现两个接口；拿到地址和令牌后填 `WMS_BASE_URL`、`WMS_TOKEN`，按规范第六节联调。启用后签收必须扫仓储条码。

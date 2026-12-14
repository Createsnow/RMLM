"""运行配置：全部从环境变量读取，开发环境有默认值。"""
import os
from pathlib import Path

from sqlalchemy.engine import URL


def _env(name: str, default: str = "") -> str:
    """读取环境变量；未设置或为空时取默认值。值原样返回（密码可含 # = @ 等字符）。"""
    v = os.getenv(name)
    return default if v is None or v == "" else v


def _int(name: str, default: int) -> int:
    v = _env(name).strip()
    return int(v) if v else default


def _int_list(name: str) -> list[int]:
    """解析逗号分隔的整数列表（如 WECOM_SYNC_DEPTS=12,34），自动去重。"""
    return list(dict.fromkeys(int(p.strip()) for p in _env(name).split(",") if p.strip()))


def to_async_database_url(url: str) -> str:
    """将常见同步数据库连接串自动适配为 SQLAlchemy AsyncIO 驱动（兼容旧 .env / CI 配置）。"""
    if url.startswith("mysql+pymysql://"):
        return "mysql+asyncmy://" + url.removeprefix("mysql+pymysql://")
    if url.startswith("mysql://"):
        return "mysql+asyncmy://" + url.removeprefix("mysql://")
    if url.startswith("sqlite:///"):
        return "sqlite+aiosqlite:///" + url.removeprefix("sqlite:///")
    if url.startswith("sqlite://"):
        return "sqlite+aiosqlite://" + url.removeprefix("sqlite://")
    return url


def _database_url() -> str:
    """优先用完整连接串 RMLM_DATABASE_URL（兼容旧配置 / 测试）；否则由 DB_HOST 等分项拼出。"""
    full = _env("RMLM_DATABASE_URL")
    if full:
        return to_async_database_url(full)
    url = URL.create(
        "mysql+asyncmy",
        username=_env("DB_USER", "rmlm"),
        password=_env("DB_PASSWORD", "rmlm_dev"),  # URL.create 会处理密码里的特殊字符
        host=_env("DB_HOST", "127.0.0.1"),
        port=_int("DB_PORT", 3306),
        database=_env("DB_NAME", "rmlm"),
        query={"charset": "utf8mb4"},
    )
    return url.render_as_string(hide_password=False)


# 示例文件里出现过的占位值：照抄这些上线等于没设密钥，任何人都能伪造登录凭证
WEAK_JWT_SECRETS = {"dev-secret-change-me", "请改成一串随机字符", "changeme", "change-me", "secret"}


def check_jwt_secret(secret: str) -> None:
    """启动时校验登录凭证签名密钥：不能为空、不能是示例占位值、至少 16 位。不合格直接拒绝启动。"""
    s = (secret or "").strip()
    if not s or s in WEAK_JWT_SECRETS or s.startswith("请") or len(s) < 16:
        raise RuntimeError("RMLM_JWT_SECRET 未设置、仍是示例值或少于 16 位：请在 .env 里改成一串随机字符"
                           "（如 python -c \"import secrets;print(secrets.token_urlsafe(32))\"）后再启动")


class Settings:
    def __init__(self) -> None:
        # ---------- 数据库（MySQL 8 · asyncmy 异步引擎）与多进程运行参数
        self.database_url: str = _database_url()
        self.workers: int = max(1, _int("RMLM_WORKERS", 2))
        self.db_pool_size: int = max(1, _int("RMLM_DB_POOL_SIZE", 10))
        self.db_max_overflow: int = max(0, _int("RMLM_DB_MAX_OVERFLOW", 20))
        self.db_pool_recycle: int = max(60, _int("RMLM_DB_POOL_RECYCLE", 3600))
        self.db_null_pool: bool = _env("RMLM_DB_NULL_POOL", "0") == "1"

        # ---------- 安全与登录
        self.jwt_secret: str = _env("RMLM_JWT_SECRET")  # 启动时由 check_jwt_secret 校验
        self.jwt_hours: int = _int("RMLM_JWT_HOURS", 12)
        # 严格职责分离（SoD）内控开关：0 = 开发/测试兼容（管理员可单账号自审/自复核冲销/自关差异）；
        # 1 = 生产严格内控（系统管理员同样受单据级职责分离约束：不可自审、不可自发自复冲销、不可自认自关差异）
        self.strict_sod: bool = _env("RMLM_STRICT_SOD", "0") == "1"
        # 开单数量允许超出申请数量的比例（%）：0 = 不允许超出（默认）；如光缆裁长常略多于申请，可设 5 / 10
        self.over_issue_pct: int = _int("RMLM_OVER_ISSUE_PCT", 0)

        # ---------- 照片 / 静态文件
        self.photo_dir: Path = Path(_env("RMLM_PHOTO_DIR", "./data/photos")).resolve()
        self.photo_max_kb: int = _int("RMLM_PHOTO_MAX_KB", 300)
        self.watermark_font: str = _env("RMLM_WATERMARK_FONT").strip()  # 空 = 按 photos.FONT_CANDIDATES 自动找中文字体
        self.static_dir: Path = Path(
            _env("RMLM_STATIC_DIR", str(Path(__file__).resolve().parents[3] / "frontend" / "dist"))
        )
        # ---------- 定时任务 / 管理员
        self.enable_scheduler: bool = _env("RMLM_SCHEDULER", "1") == "1"
        self.admin_username: str = _env("RMLM_ADMIN_USER", "admin")
        self.admin_password: str = _env("RMLM_ADMIN_PASSWORD", "admin123")
        # 对外访问地址（企微消息里的链接、网页授权回调都用它），例如 https://rmlm.example.com
        self.public_url: str = _env("RMLM_PUBLIC_URL").strip().rstrip("/")

        # ---------- 金蝶云星空 WebAPI（只读）。密钥只放 .env，不要写进代码或仓库。
        self.k3_server_url: str = _env("K3_SERVER_URL").strip()
        self.k3_acct_id: str = _env("K3_ACCT_ID").strip()
        self.k3_username: str = _env("K3_USERNAME").strip()
        self.k3_app_id: str = _env("K3_APP_ID").strip()
        self.k3_app_secret: str = _env("K3_APP_SECRET").strip()
        self.k3_lcid: int = _int("K3_LCID", 2052)  # 2052 = 简体中文
        self.k3_use_org: str = _env("K3_USE_ORG", "100").strip()  # 使用组织编码，100 = 深圳爱德泰
        # 研发领料在金蝶里的单据类型（其他出库单 STK_MisDelivery 的单据类型名称或编码，逗号分隔可配多个）。
        # 默认两类都属于研发物料管控：研发测试其他出库单、客供领料其他出库单（2026-11-25 业务补充）。
        # 只自动拉这些类型：全公司的其他出库单很多，不加区分会全部进对账差异
        self.k3_ll_bill_types: list[str] = [t.strip() for t in _env("K3_LL_BILL_TYPES", "研发测试其他出库单,客供领料其他出库单").split(",")
                                            if t.strip()]
        # 其他入库单（STK_MISCELLANEOUS）自动同步时的单据类型与源单过滤规则：
        # - K3_BF_BILL_TYPES：命中的单据类型映射为报废单（BF），默认「报废品其他入库单」；
        # - K3_TL_BILL_TYPES：退料单（TL）单据类型筛选，默认留空（不筛选，除 BF 外均同步为 TL）；
        # - K3_IN_ONLY_LINKED_LL：1（默认）= 仅同步源单为其他出库单（STK_MisDelivery）且源单属于研发领料类型（K3_LL_BILL_TYPES）
        #   的其他入库单，避免车间生产补料报废（PRD_FeedMtrl）与非研发入库灌爆镜像与对账池；0 = 不按源单过滤。
        self.k3_bf_bill_types: list[str] = [t.strip() for t in _env("K3_BF_BILL_TYPES", "报废品其他入库单").split(",")
                                            if t.strip()]
        self.k3_tl_bill_types: list[str] = [t.strip() for t in _env("K3_TL_BILL_TYPES", "").split(",")
                                            if t.strip()]
        self.k3_in_only_linked_ll: bool = _env("K3_IN_ONLY_LINKED_LL", "1") == "1"
        # 登录 / 查询 / 查看单据的超时（秒）；旧配置 K3_TIMEOUT 仍可用，作为查询超时的默认值
        self.k3_login_timeout: int = _int("K3_LOGIN_TIMEOUT", 30)
        self.k3_query_timeout: int = _int("K3_QUERY_TIMEOUT", _int("K3_TIMEOUT", 120))
        self.k3_view_timeout: int = _int("K3_VIEW_TIMEOUT", 60)
        # 分页查询失败（超时、断连、5xx）时的重试次数与间隔（秒）
        self.k3_page_retries: int = _int("K3_PAGE_RETRIES", 3)
        self.k3_page_retry_seconds: int = _int("K3_PAGE_RETRY_SECONDS", 10)
        # 金蝶领料单首次同步（以及手动"全量同步"）的起始日期：只拉修改日期在此之后的单据。
        # K3_SYNC_START_DATE 填固定日期（YYYY-MM-DD）优先；不填则按 K3_SYNC_START_MONTHS 取"今天往前 N 个月"（默认 3）。
        # 首次同步之后按增量水位拉取，不再受此限制。
        self.k3_sync_start_date: str = _env("K3_SYNC_START_DATE").strip()
        self.k3_sync_start_months: int = _int("K3_SYNC_START_MONTHS", 3)

        # ---------- 企业微信自建应用。密钥只放 .env。
        self.wecom_corp_id: str = _env("WECOM_CORP_ID").strip()
        self.wecom_agent_id: str = _env("WECOM_AGENT_ID").strip()
        self.wecom_secret: str = _env("WECOM_SECRET").strip()  # 应用 Secret：网页授权、发消息
        self.wecom_contact_secret: str = _env("WECOM_CONTACT_SECRET").strip()  # 通讯录同步 Secret（只读，一般留空即可）
        # 可选白名单部门 / 标签（逗号分隔；留空时自动读取企微自建应用的“可见范围”同步通讯录目录，仍不自动建系统账号）
        self.wecom_sync_depts: list[int] = _int_list("WECOM_SYNC_DEPTS")
        self.wecom_sync_tags: list[int] = _int_list("WECOM_SYNC_TAGS")
        # 可选：企微成员扩展属性（extattr）中存放工号的字段名（逗号分隔；留空自动匹配“工号 / 员工工号 / 员工编号 / 编号”）
        self.wecom_emp_no_attr: str = _env("WECOM_EMP_NO_ATTR").strip()
        self.wecom_api_base: str = _env("WECOM_API_BASE", "https://qyapi.weixin.qq.com").rstrip("/")

        # ---------- 仓储系统（实物条码由仓储赋码；接口见 docs/仓储接口规范.md）。令牌只放 .env。
        self.wms_base_url: str = _env("WMS_BASE_URL").strip().rstrip("/")
        self.wms_token: str = _env("WMS_TOKEN").strip()
        self.wms_timeout: int = _int("WMS_TIMEOUT", 10)

    @property
    def wms_enabled(self) -> bool:
        """地址和令牌都填才启用；未启用时由本系统发 RM 临时码（仅供开发、测试、演示）。"""
        return bool(self.wms_base_url and self.wms_token)

    @property
    def k3_enabled(self) -> bool:
        """金蝶连接五项都填上才启用（未填全时物料用 Excel 导入）。"""
        return all((self.k3_server_url, self.k3_acct_id, self.k3_username, self.k3_app_id, self.k3_app_secret))

    @property
    def wecom_enabled(self) -> bool:
        return all((self.wecom_corp_id, self.wecom_agent_id, self.wecom_secret))


settings = Settings()

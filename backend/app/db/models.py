"""数据模型。

原则：
- 独立表设计：不使用数据库物理外键（关联关系由应用层与 ORM primaryjoin 维护）、不分表，唯一完整建表 SQL 见 app/db/migration/V1__init.sql（镜像同步至 deploy/schema.sql）；
- 事件表 event 只增不改（除"待审"类事件的审核结果字段），结存与状态全部由事件推导；
- 金蝶只读：erp_doc / erp_line 是从金蝶读取（或手工录入、Excel 导入）的单据镜像，中台不回写金蝶。
"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..core import clock
from . import Base

Qty = Numeric(14, 3)
Money = Numeric(14, 4)


def _now() -> datetime:
    return clock.now()


# ---------------------------------------------------------------- 账号与组织
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    emp_no: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str | None] = mapped_column(String(64))
    manager_id: Mapped[int | None] = mapped_column(Integer, index=True)
    roles: Mapped[str] = mapped_column(String(255), default="USER")  # 逗号分隔
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime)
    freeze_reason: Mapped[str | None] = mapped_column(String(255))
    unfrozen_at: Mapped[datetime | None] = mapped_column(DateTime)
    unfrozen_by: Mapped[int | None] = mapped_column(Integer)
    password_hash: Mapped[str] = mapped_column(String(128))
    wecom_userid: Mapped[str | None] = mapped_column(String(64))  # 企业微信 UserID，用于免密登录、通讯录同步、消息推送
    # 改密码 / 重置密码时 token_version + 1，旧登录凭证随即失效
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    manager: Mapped["User | None"] = relationship(
        primaryjoin="foreign(User.manager_id) == remote(User.id)",
    )

    __table_args__ = (Index("ux_users_wecom_userid", "wecom_userid", unique=True),)

    @property
    def role_set(self) -> set[str]:
        return {r for r in (self.roles or "").split(",") if r}


class Delegate(Base):
    """代理审核：代理人限被代理人的同级或上级。"""
    __tablename__ = "delegate"
    id: Mapped[int] = mapped_column(primary_key=True)
    principal_id: Mapped[int] = mapped_column(Integer, index=True)
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ---------------------------------------------------------------- 主数据
class Project(Base):
    __tablename__ = "project"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    closed: Mapped[bool] = mapped_column(Boolean, default=False)  # ERP 结项状态
    source: Mapped[str] = mapped_column(String(16), default="ERP")  # ERP / LOCAL
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class Material(Base):
    __tablename__ = "material"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    spec: Mapped[str | None] = mapped_column(String(255))
    unit: Mapped[str] = mapped_column(String(16))
    unit_price: Mapped[Decimal | None] = mapped_column(Money)  # 从 ERP 同步
    category: Mapped[str | None] = mapped_column(String(64))  # 金蝶物料分组
    active: Mapped[bool] = mapped_column(Boolean, default=True)  # 金蝶已禁用的物料置 False：保留历史引用，不能再申请
    erp_id: Mapped[int | None] = mapped_column(Integer)  # 金蝶物料内码 FMaterialId
    synced_at: Mapped[datetime | None] = mapped_column(DateTime)  # 最近一次从金蝶同步的时间
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class Location(Base):
    """库位 / 工位 / 报废箱。"""
    __tablename__ = "location"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16), default="STOCK")  # STOCK / STATION / SCRAP_BOX
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class DictItem(Base):
    __tablename__ = "dict_item"
    __table_args__ = (UniqueConstraint("dict_type", "code", name="ux_dict_item_type_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dict_type: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64))
    meaning: Mapped[str | None] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)


class Sequence(Base):
    __tablename__ = "seq"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


# ---------------------------------------------------------------- 申请与审核
class Requisition(Base):
    __tablename__ = "requisition"
    id: Mapped[int] = mapped_column(primary_key=True)
    no: Mapped[str] = mapped_column(String(32), unique=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)  # 申请人 = 使用人
    created_by: Mapped[int] = mapped_column(Integer, index=True)  # ≠ user_id 时为代申请（代登留痕）
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    customer_code: Mapped[str | None] = mapped_column(String(32))
    reason_code: Mapped[str] = mapped_column(String(8))
    remark: Mapped[str] = mapped_column(Text)
    expected_return: Mapped[date] = mapped_column(Date)
    long_cycle: Mapped[bool] = mapped_column(Boolean, default=False)
    long_cycle_months: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")  # PENDING/APPROVED/REJECTED/RETURNED/CANCELLED
    approver_id: Mapped[int | None] = mapped_column(Integer, index=True)
    escalated_to_id: Mapped[int | None] = mapped_column(Integer, index=True)
    escalation: Mapped[int] = mapped_column(Integer, default=0)  # 0 无 / 1 已提醒 / 2 已升级
    decided_by: Mapped[int | None] = mapped_column(Integer)
    decided_as: Mapped[str | None] = mapped_column(String(16))  # SELF / DELEGATE / ESCALATED / ROLE / ADMIN
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str | None] = mapped_column(String(255))
    # 领料执行岗：接单锁定（防多专员撞单）与退单打回
    issue_claimed_by: Mapped[int | None] = mapped_column(Integer)
    issue_claimed_at: Mapped[datetime | None] = mapped_column(DateTime)
    returned_by: Mapped[int | None] = mapped_column(Integer)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime)
    return_note: Mapped[str | None] = mapped_column(String(255))
    # 领料申请流转与审批历史（提交、修改、重提、审核、接单/释放、退单、撤回、绑定/撤绑）
    logs: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    items: Mapped[list["ReqItem"]] = relationship(
        primaryjoin="Requisition.id == foreign(ReqItem.req_id)",
        back_populates="req",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class ReqItem(Base):
    __tablename__ = "req_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    req_id: Mapped[int] = mapped_column(Integer, index=True)
    material_id: Mapped[int] = mapped_column(Integer, index=True)
    qty: Mapped[Decimal] = mapped_column(Qty)
    req: Mapped[Requisition] = relationship(
        primaryjoin="foreign(ReqItem.req_id) == Requisition.id",
        back_populates="items",
    )


# ---------------------------------------------------------------- 金蝶单据镜像（只读）
class ErpDoc(Base):
    __tablename__ = "erp_doc"
    id: Mapped[int] = mapped_column(primary_key=True)
    no: Mapped[str] = mapped_column(String(64), unique=True)
    doc_type: Mapped[str] = mapped_column(String(8))  # LL 领料 / AB A转B / TL 退料 / BF 报废 / TZ 调整
    doc_date: Mapped[date] = mapped_column(Date)
    posted: Mapped[bool] = mapped_column(Boolean, default=False)  # 本系统对账人员手动确认的过账状态
    posted_by: Mapped[int | None] = mapped_column(Integer)  # 过账确认人 users.id
    posted_at: Mapped[datetime | None] = mapped_column(DateTime)  # 过账确认时间
    erp_doc_status: Mapped[str | None] = mapped_column(String(8))  # 金蝶单据状态 FDocumentStatus：Z暂存/A创建/B审核中/C已审核/D重新审核
    erp_cancel_status: Mapped[str | None] = mapped_column(String(8))  # 金蝶作废状态 FCancelStatus：A未作废/B已作废
    erp_bill_type: Mapped[str | None] = mapped_column(String(64))  # 金蝶单据类型 FBillTypeID.FName
    erp_modified_at: Mapped[datetime | None] = mapped_column(DateTime)  # 金蝶修改时间 FModifyDate
    remark: Mapped[str | None] = mapped_column(String(255))
    ref_doc_no: Mapped[str | None] = mapped_column(String(64))  # 调整单所调整的原单
    finance_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    finance_by: Mapped[int | None] = mapped_column(Integer)
    received: Mapped[bool] = mapped_column(Boolean, default=False)  # 退料/报废：实物收货确认（领料执行岗）
    received_by: Mapped[int | None] = mapped_column(Integer)
    received_at: Mapped[datetime | None] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(16), default="MANUAL")  # MANUAL / IMPORT / API
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    @property
    def erp_approved(self) -> bool:
        """金蝶审核有效状态（仅当 erp_doc_status == 'C' 且 erp_cancel_status != 'B'）：
        用于签收、分摊核销、实物确认、参与对账与确认过账前置校验，与本系统对账过账状态 posted 完全解耦。"""
        return self.erp_doc_status == "C" and self.erp_cancel_status != "B"

    lines: Mapped[list["ErpLine"]] = relationship(
        primaryjoin="ErpDoc.id == foreign(ErpLine.doc_id)",
        back_populates="doc",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class ErpLine(Base):
    __tablename__ = "erp_line"
    __table_args__ = (UniqueConstraint("doc_id", "line_no", name="ux_erp_line_doc_line"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(Integer)
    line_no: Mapped[int] = mapped_column(Integer)
    material_id: Mapped[int] = mapped_column(Integer, index=True)
    qty: Mapped[Decimal] = mapped_column(Qty)  # 调整单可为负
    project_code: Mapped[str | None] = mapped_column(String(64))
    unit_price: Mapped[Decimal | None] = mapped_column(Money)
    ref_line_no: Mapped[int | None] = mapped_column(Integer)  # 调整单所调整的原单行
    erp_entry_id: Mapped[int | None] = mapped_column(Integer, index=True)  # 金蝶明细行分录内码 FEntity_FEntryId
    src_bill_type: Mapped[str | None] = mapped_column(String(64))  # 金蝶源单类型 FSrcBillTypeId（如 STK_MisDelivery）
    src_bill_no: Mapped[str | None] = mapped_column(String(64), index=True)  # 金蝶源单编号 FSrcBillNo
    src_entry_id: Mapped[int | None] = mapped_column(Integer, index=True)  # 金蝶源单明细行内码 FEntity_Link_FSId
    doc: Mapped[ErpDoc] = relationship(
        primaryjoin="foreign(ErpLine.doc_id) == ErpDoc.id",
        back_populates="lines",
    )


# ---------------------------------------------------------------- 领用台账
class LedgerLine(Base):
    __tablename__ = "ledger_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)  # 当前有效物料码（签收前为系统内部编号）
    root_id: Mapped[int | None] = mapped_column(Integer)  # 根行（父行）id，根行指向自己
    parent_id: Mapped[int | None] = mapped_column(Integer, index=True)
    level: Mapped[int] = mapped_column(Integer, default=1)  # 1 父行 / 2 子行
    requisition_id: Mapped[int] = mapped_column(Integer, index=True)
    req_item_id: Mapped[int | None] = mapped_column(Integer, index=True)
    # 一张领料单行出了几个仓储条码，签收时就分成几条领用行（一个码只挂一行），所以这里不唯一
    erp_line_id: Mapped[int | None] = mapped_column(Integer, index=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    material_id: Mapped[int] = mapped_column(Integer, index=True)
    qty: Mapped[Decimal] = mapped_column(Qty)  # 本行初始数量
    unit_price: Mapped[Decimal | None] = mapped_column(Money)
    user_id: Mapped[int] = mapped_column(Integer, index=True)  # 领用人
    holder_id: Mapped[int] = mapped_column(Integer, index=True)  # 当前持有人
    location_id: Mapped[int | None] = mapped_column(Integer, index=True)
    # 外出（D08 委外加工 / D09 展会·出差）时的临时位置，自定义文本；回到固定库位后清空
    location_text: Mapped[str | None] = mapped_column(String(128))
    due_date: Mapped[date] = mapped_column(Date)
    long_cycle: Mapped[bool] = mapped_column(Boolean, default=False)
    long_cycle_lapsed: Mapped[bool] = mapped_column(Boolean, default=False)  # 季度未确认 → 按标准类
    long_cycle_max: Mapped[date | None] = mapped_column(Date)  # 当前许可的最长期限
    signed: Mapped[bool] = mapped_column(Boolean, default=False)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    lock_reason: Mapped[str | None] = mapped_column(String(255))
    self_issue: Mapped[bool] = mapped_column(Boolean, default=False)  # 自领自开
    issued_by: Mapped[int | None] = mapped_column(Integer)
    split_event_id: Mapped[int | None] = mapped_column(Integer)  # 子行：由哪条拆分事件产生
    voided: Mapped[bool] = mapped_column(Boolean, default=False)  # 拆分被冲销后子行作废
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    events: Mapped[list["Event"]] = relationship(
        primaryjoin="LedgerLine.id == foreign(Event.line_id)",
        back_populates="line",
        order_by="Event.id",
        lazy="selectin",
    )


class MaterialCode(Base):
    """物料码。正式环境由仓储系统赋码（签收时扫码绑定、拆分时向仓储申请新码）；
    未配置仓储接口时由本系统发 RM 开头的临时码。"""
    __tablename__ = "material_code"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    line_id: Mapped[int] = mapped_column(Integer, index=True)
    parent_code: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(8), default="RM")  # WMS 仓储条码 / RM 本系统临时码
    layer: Mapped[int] = mapped_column(Integer, default=1)  # 最多 3 层
    qty_init: Mapped[Decimal] = mapped_column(Qty)
    replaced: Mapped[bool] = mapped_column(Boolean, default=False)  # B4 已拆分替换
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Event(Base):
    __tablename__ = "event"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(Integer, index=True)
    code: Mapped[str | None] = mapped_column(String(64))
    etype: Mapped[str] = mapped_column(String(16))
    qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    dest: Mapped[str | None] = mapped_column(String(8))
    is_loss: Mapped[bool] = mapped_column(Boolean, default=False)
    loss_reason: Mapped[str | None] = mapped_column(String(8))
    scrap_mode: Mapped[str | None] = mapped_column(String(8))  # RESIDUE / WHOLE
    scrap_reason: Mapped[str | None] = mapped_column(String(32))
    box: Mapped[str | None] = mapped_column(String(32))
    location_id: Mapped[int | None] = mapped_column(Integer)
    to_user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    note: Mapped[str | None] = mapped_column(Text)
    operator_id: Mapped[int] = mapped_column(Integer, index=True)
    holder_id: Mapped[int] = mapped_column(Integer, index=True)  # 发生时的持有人
    is_proxy: Mapped[bool] = mapped_column(Boolean, default=False)
    photos: Mapped[list | None] = mapped_column(JSON)
    reverses_id: Mapped[int | None] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="EFFECTIVE")  # EFFECTIVE / PENDING / REJECTED
    reviewed_by: Mapped[int | None] = mapped_column(Integer)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    extra: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    line: Mapped[LedgerLine] = relationship(
        primaryjoin="foreign(Event.line_id) == LedgerLine.id",
        back_populates="events",
    )


class DocAlloc(Base):
    """退料单 / 报废单行 ↔ 中台事件 的分摊（多对多）。"""
    __tablename__ = "doc_alloc"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # RET / SCRAP
    erp_line_id: Mapped[int] = mapped_column(Integer, index=True)
    event_id: Mapped[int] = mapped_column(Integer, index=True)
    qty: Mapped[Decimal] = mapped_column(Qty)
    cross_doc: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ScrapBatch(Base):
    __tablename__ = "scrap_batch"
    id: Mapped[int] = mapped_column(primary_key=True)
    no: Mapped[str] = mapped_column(String(32), unique=True)
    box: Mapped[str] = mapped_column(String(32))
    week: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(16), default="OPEN")  # OPEN / BOUND
    erp_doc_id: Mapped[int | None] = mapped_column(Integer, index=True)
    event_ids: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ---------------------------------------------------------------- 对账与关账
class ReconDiff(Base):
    __tablename__ = "recon_diff"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    period: Mapped[str] = mapped_column(String(7), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    erp_doc_no: Mapped[str | None] = mapped_column(String(64))
    erp_line_no: Mapped[int | None] = mapped_column(Integer)
    line_id: Mapped[int | None] = mapped_column(Integer)
    event_id: Mapped[int | None] = mapped_column(Integer)
    material_id: Mapped[int | None] = mapped_column(Integer)
    erp_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    detail_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    diff: Mapped[Decimal] = mapped_column(Qty, default=0)
    owner_id: Mapped[int | None] = mapped_column(Integer, index=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime)
    reason_code: Mapped[str | None] = mapped_column(String(8))
    method: Mapped[str | None] = mapped_column(String(16))  # REVERSAL / ADJUST
    method_ref: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(255))
    state: Mapped[str] = mapped_column(String(16), default="OPEN")  # OPEN / CLAIMED / RESOLVED
    escalation: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)


# ---------------------------------------------------------------- 待办、照片、审计
class Todo(Base):
    __tablename__ = "todo"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(255))
    ref_type: Mapped[str | None] = mapped_column(String(24))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    level: Mapped[int] = mapped_column(Integer, default=1)  # 1 责任人 / 2 直属上级 / 3 月度经营会
    is_notice: Mapped[bool] = mapped_column(Boolean, default=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime)
    state: Mapped[str] = mapped_column(String(16), default="OPEN")  # OPEN / DONE / CANCELLED
    parent_id: Mapped[int | None] = mapped_column(Integer)
    escalated: Mapped[int] = mapped_column(Integer, default=0)
    # 企业微信消息推送（仅纯通知类 is_notice=True 走企微自建应用消息通道）：
    # None 不推送（未启用、非通知待办或本人没有企微账号）/ PENDING 待发 / SENT 已发 / FAIL 多次失败放弃
    push_state: Mapped[str | None] = mapped_column(String(8), index=True)
    push_tries: Mapped[int] = mapped_column(Integer, default=0)
    # 企业微信原生「待办」（需处理待办 is_notice=False 走企微 JS-SDK createTodo + 服务端 todo/update 销项）：
    # wecom_todo_state: None 未创建 / OPEN 已创建进行中 / CLOSING 待同步完成 / CLOSED 已同步完成 / CLOSE_FAIL 多次失败放弃
    wecom_todo_id: Mapped[str | None] = mapped_column(String(128), index=True)
    wecom_todo_state: Mapped[str | None] = mapped_column(String(16), index=True)
    wecom_todo_tries: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    done_at: Mapped[datetime | None] = mapped_column(DateTime)


class Photo(Base):
    __tablename__ = "photo"
    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String(255))
    uploader_id: Mapped[int] = mapped_column(Integer, index=True)
    size: Mapped[int] = mapped_column(Integer)
    sha1: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(255))
    status: Mapped[int] = mapped_column(Integer)
    body: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class SysSetting(Base):
    """系统设置与轻量状态键值表：同步配置、消息卡策略、定时任务水位(job:*)、月度关账(period_close:*)、
    季初超期快照(snapshot:overdue:*)、字典变更(dict_changes)、双轨抽查(parallel:*)、企微部门树缓存(wecom_depts)。"""
    __tablename__ = "sys_setting"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text().with_variant(MEDIUMTEXT(), "mysql"))
    updated_by: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now)


# ---------------------------------------------------------------- 历史基线（v1.1）
class HistoryLine(Base):
    """旧台账导入的历史基线（只读）。只用于查询与总量核对：不生成领用行、不参与对账与验收指标。"""
    __tablename__ = "history_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch: Mapped[str] = mapped_column(String(32), index=True)  # 导入批次号
    row_no: Mapped[int] = mapped_column(Integer)  # Excel 行号
    doc_no: Mapped[str | None] = mapped_column(String(64), index=True)  # 金蝶出库单号
    doc_date: Mapped[date | None] = mapped_column(Date)
    project_code: Mapped[str] = mapped_column(String(64))
    project_source: Mapped[str] = mapped_column(String(16))  # SHEET 原表 / ERP 出库单回填 / VIRTUAL 试制-未立项
    customer_code: Mapped[str | None] = mapped_column(String(32))
    material_code: Mapped[str | None] = mapped_column(String(64))
    material_name: Mapped[str | None] = mapped_column(String(128))
    spec: Mapped[str | None] = mapped_column(String(255))
    unit: Mapped[str | None] = mapped_column(String(16))
    qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    user_name: Mapped[str | None] = mapped_column(String(64))
    holder_name: Mapped[str | None] = mapped_column(String(64))
    location_text: Mapped[str | None] = mapped_column(String(128))
    dest_raw: Mapped[str | None] = mapped_column(String(255))  # 原表"去向 / 现状"原文
    dest_code: Mapped[str | None] = mapped_column(String(8))  # 按转换规则归一后的去向，未命中为空
    rule: Mapped[str | None] = mapped_column(String(64))  # 命中的转换规则
    remark: Mapped[str | None] = mapped_column(Text)
    imported_by: Mapped[int] = mapped_column(Integer)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ---------------------------------------------------------------- 企业微信通讯录成员缓存（目录池，不自动建系统账号）
class WeComMember(Base):
    """企业微信可见范围内的成员目录缓存（姓名、工号、岗位、直属上级等），开通账号时自动带入。"""
    __tablename__ = "wecom_member"
    userid: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), index=True)
    emp_no: Mapped[str | None] = mapped_column(String(32), index=True)
    position: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(128))
    main_dept_id: Mapped[int | None] = mapped_column(Integer, index=True)
    dept_ids: Mapped[list | None] = mapped_column(JSON)
    direct_leader: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[int] = mapped_column(Integer, default=1)  # 1 已激活 / 2 已禁用 / 4 未激活 / 5 退出企业
    in_scope: Mapped[bool] = mapped_column(Boolean, default=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

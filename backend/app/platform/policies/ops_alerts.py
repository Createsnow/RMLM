"""系统告警保留原文，按当前查看人决定是否只展示督办摘要。"""
from sqlalchemy import and_, case, literal, or_

from ...db.models import Todo, User
from .roles import has_perm

OPS_ALERT_META: list[dict] = [
    {"code": "LOCKED_LINE", "name": "结存异常自动锁行", "desc": "每 15 分钟巡检发现结存小于 0 或大于初始量", "recipients": "系统管理员"},
    {"code": "SYNC_FAIL", "name": "金蝶 / 企微同步失败或跳过", "desc": "单据/物料/通讯录同步异常或跳过无权账号", "recipients": "系统管理员，金蝶单据同步跳过另通知领料对账员"},
    {"code": "JOB_FAIL", "name": "后台定时任务出错", "desc": "任意后台巡检步骤抛出异常", "recipients": "系统管理员"},
]
OPS_ALERT_KINDS = tuple(item["code"] for item in OPS_ALERT_META)
SYNC_SOURCES = ("job", "erpsync", "wecom_sync", "material_sync")
LOCK_LABELS = ("结存异常已锁行", "锁行：")
SECONDARY = "【二级】系统告警已超过 48 小时未处理，请提醒系统管理员跟进。"
TERTIARY = "【三级挂账】系统告警已超过 3 天未处理，请提醒系统管理员跟进。"


def can_read_alert(user: User, ref_type: str | None) -> bool:
    # 金蝶跳单由领料对账员和管理员共同处理。财务的单据只读权限不含同步异常详情。
    return has_perm(user, "sys:audit") or (ref_type == "erpsync" and has_perm(user, "erp:manage"))


def restricted_alert(user: User, task: Todo) -> bool:
    """原始任务和二级督办保留告警类型。三级通知需按来源分类。"""
    return task.kind in OPS_ALERT_KINDS and not can_read_alert(user, task.ref_type)


def alert_summary_sql(user: User):
    """NULL 表示可以展示原文。列表和关键字筛选共用，覆盖旧记录和换岗后的历史消息。"""
    if can_read_alert(user, None):
        return literal(None)
    # 三级统一存为 NOTICE，按来源识别。锁行与普通台账共用 line，需区分事件。
    third = and_(
        Todo.is_notice.is_(True), Todo.title.startswith("【三级挂账】"),
        or_(
            Todo.ref_type.in_(("jobstep", *SYNC_SOURCES)),
            and_(Todo.ref_type == "line",
                 or_(*(Todo.title.startswith("【三级挂账】" + label) for label in LOCK_LABELS))),
        ),
    )
    primary_or_secondary = Todo.kind.in_(OPS_ALERT_KINDS)
    return case(
        (and_(Todo.ref_type == "erpsync", can_read_alert(user, "erpsync")), None),
        (third, TERTIARY),
        (and_(primary_or_secondary, Todo.level == 2), SECONDARY),
        (primary_or_secondary, "系统告警，请联系系统管理员。"),
    )

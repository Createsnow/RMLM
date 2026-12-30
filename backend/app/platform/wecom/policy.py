"""企业微信消息卡统一推送总控策略：全事件分类、开关控制、周期汇总与防刷屏折叠。

架构说明：
- 对账差异（recon）沿用 recon_card.py 与 sys_setting(key="recon_card_push_config")，100% 向后兼容既有接口与测试；
- 本模块管理其余全部业务事件（sys_setting key="wecom_card_policy"），涵盖 4 大业务通道：
  1. realtime_todos  : 实时业务待办（9 类强时效单据任务，企微内走原生待办 + 可选直达卡片，浏览器/后台走即时兜底卡）
  2. instant_notices : 即时业务通知（覆盖全部 19 处纯通知，分「重要结果与催办」与「低打扰回执/代操作」两档）
  3. erp_alerts      : ERP 单据异常与关账（ERP_UNBOUND / ERP_UNPOSTED / CLOSE_REMIND 及升级，默认关闭，开启推荐定时汇总）
  4. ledger_alerts   : 台账到期与周期预警（OVERDUE / RENEW_REMIND / PROJECT_CLOSED / LAB_CONCLUSION / QCONFIRM / UNFREEZE / OFFBOARD 及升级，默认工作日定时汇总）
  5. ops_alerts      : 系统运维告警（LOCKED_LINE / SYNC_FAIL / JOB_FAIL 及升级，默认开启并按人折叠防刷屏）
- 零表结构变更：配置与定时汇总状态均落库 sys_setting（job:erp_card_digest / job:ledger_card_digest）。
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import clock
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import LedgerLine, SysSetting, Todo, User
from ..common import JobState, get_job, users_with_role
from ..policies import has_perm, visible_user_ids
from ..policies.eligibility import eligible_ids, is_clearing
from . import escalation, recon_card
from .client import WeComClient, is_single_userid, make_client
from .constants import WeComError
from .realtime_delivery import RealtimeBatch
from .digest_delivery import deliver_digest, recipient_signature

log = logging.getLogger("rmlm.wecom.policy")

POLICY_KEY = "wecom_card_policy"
ERP_DIGEST_JOB = "erp_card_digest"
LEDGER_DIGEST_JOB = "ledger_card_digest"

DIGEST_JOB_BY_CHANNEL: dict[str, str] = {
    "erp_alerts": ERP_DIGEST_JOB,
    "ledger_alerts": LEDGER_DIGEST_JOB,
}

# ------------------------------------------------------------------ 事件全量分类目录
REALTIME_TODO_META: list[dict] = [
    {"code": "APPROVE", "name": "领料申请待审核", "desc": "首次提交、重提或换主审时派发，24 小时未审另升上一级", "recipients": "主审和有效代理。没有其他主审时派给有自审权限的使用人"},
    {"code": "ISSUE", "name": "审核通过待开单", "desc": "审核通过、释放接单或撤绑重开", "recipients": "当前接单人，未接单时为全体领料对账员"},
    {"code": "SIGN", "name": "已过账待签收", "desc": "金蝶领料单已绑定过账，催使用人扫码拍照签收", "recipients": "领用人 / 持有人"},
    {"code": "TRANSFER_CONFIRM", "name": "转交待确认接收", "desc": "内部转交或外部转交指派后，待受让人确认", "recipients": "受让人"},
    {"code": "TRANSFER_ASSIGN", "name": "外部受让待指派", "desc": "受让人不在通讯录，需领料对账员指派系统账号", "recipients": "全体领料对账员"},
    {"code": "RETURN_DOC", "name": "退库待核销", "desc": "登记良品退库或整件报废退库后通知核销", "recipients": "全体领料对账员"},
    {"code": "LINE_APPROVE", "name": "续期 / 改归还日待审", "desc": "长周期续期或修改预计归还日审批", "recipients": "当前持有人的主审和有效代理。没有其他主审时派给有自审权限的持有人"},
    {"code": "REVERSAL_REVIEW", "name": "冲销待复核", "desc": "冲销申请经复核通过后生效", "recipients": "在岗且具有关账复核权限的人员，含符合条件的发起人"},
    {"code": "DICT_APPROVE", "name": "字典变更待批准", "desc": "系统管理员提出数据字典新增/停用/改名", "recipients": "全体审核岗，无人时由管理员接收"},
]
REALTIME_TODO_KINDS: tuple[str, ...] = tuple(x["code"] for x in REALTIME_TODO_META)

IMPORTANT_NOTICE_META: list[dict] = [
    {"code": "APPROVE_REMIND_4H", "name": "4 小时未审核催办", "desc": "领料申请超过 4 小时未审的定时催办", "recipients": "主审和有效代理"},
    {"code": "REQ_DECIDE", "name": "领料申请审核结果", "desc": "领料申请已通过或被驳回", "recipients": "使用人"},
    {"code": "REQ_RETURNED", "name": "领料专员退单", "desc": "申请因缺料/有误被退单打回重提", "recipients": "使用人 / 代申请人"},
    {"code": "LINE_UNBIND", "name": "撤销未签收开单绑定", "desc": "领料专员撤销尚未签收的错绑领用行", "recipients": "持有人"},
    {"code": "TRANSFER_CHANGE", "name": "转交指派 / 撤回 / 拒绝", "desc": "外部转交已指派、转交被撤回或被拒绝接收", "recipients": "原持有人 / 受让人"},
    {"code": "LINE_REQ_DECIDE", "name": "续期 / 改期审核结果", "desc": "长周期续期或改归还日申请通过或驳回", "recipients": "申请操作人"},
    {"code": "FREEZE_STATUS", "name": "超期冻结 / 解冻 / 确认过期", "desc": "超期 2 周冻结新领用、账号解冻、季度确认过期转标准类", "recipients": "持有人 / 被解冻人"},
    {"code": "REVERSAL_RESULT", "name": "冲销复核结果与解锁", "desc": "冲销审核结果、冲销修正结存后解锁或管理员手动解锁", "recipients": "冲销发起人 / 持有人"},
    {"code": "DELEGATE_SET", "name": "代理审核人设置通知", "desc": "设置临时代理审核人", "recipients": "代理人，代设时另告知委托人"},
]
LOW_NOISE_NOTICE_META: list[dict] = [
    {"code": "PROXY_ACTION", "name": "代提交 / 代修改 / 代登记", "desc": "他人代提交申请、代改申请或代登记耗用/暂存等事件", "recipients": "使用人 / 持有人"},
    {"code": "TRANSFER_ACCEPTED", "name": "转交已确认接收回执", "desc": "受让人已确认接收转交物料的完成回执", "recipients": "原持有人，代确认时另告知受让人"},
    {"code": "QCONFIRM_DONE", "name": "下属季度确认完成回执", "desc": "下属完成长周期物料季度在用确认的告知", "recipients": "直属上级"},
]
IMPORTANT_NOTICE_CODES: tuple[str, ...] = tuple(x["code"] for x in IMPORTANT_NOTICE_META)
LOW_NOISE_NOTICE_CODES: tuple[str, ...] = tuple(x["code"] for x in LOW_NOISE_NOTICE_META)
ALL_NOTICE_CODES: tuple[str, ...] = IMPORTANT_NOTICE_CODES + LOW_NOISE_NOTICE_CODES

ERP_ALERT_META: list[dict] = [
    {"code": "ERP_UNBOUND", "name": "ERP 有单无明细（补登领用行）", "desc": "已过账领料单入库超 24 小时未绑定领用行（每 15 分钟巡检）", "recipients": "全体领料对账员"},
    {"code": "ERP_UNPOSTED", "name": "金蝶单据反审核 / 作废", "desc": "金蝶同步发现单据反审核或作废，需核对已签收/分摊明细", "recipients": "全体领料对账员"},
    {"code": "CLOSE_REMIND", "name": "月末关账提醒", "desc": "每月首日提醒 3 日前完成上月中台关账", "recipients": "关账复核员"},
]
ERP_ALERT_KINDS: tuple[str, ...] = tuple(x["code"] for x in ERP_ALERT_META)
ERP_ALERT_LABELS: dict[str, str] = {x["code"]: x["name"] for x in ERP_ALERT_META}

LEDGER_ALERT_META: list[dict] = [
    {"code": "OVERDUE", "name": "超期未归还处理", "desc": "每日巡检：已过预计归还日且仍有结存", "recipients": "持有人"},
    {"code": "RENEW_REMIND", "name": "长周期到期前 30 天续期", "desc": "每日巡检：距长周期最长期限不足 30 天", "recipients": "持有人"},
    {"code": "PROJECT_CLOSED", "name": "项目结项须清零", "desc": "每日巡检：所属项目已结项但物料仍有结存", "recipients": "持有人"},
    {"code": "LAB_CONCLUSION", "name": "D02 送实验室超 30 天预警", "desc": "每日巡检：送可靠性实验超 30 天未回填结论", "recipients": "持有人"},
    {"code": "QCONFIRM", "name": "长周期季度在用确认", "desc": "每季度首日：7 天内确认长周期物料仍在用", "recipients": "持有人"},
    {"code": "UNFREEZE", "name": "下属被冻结待解冻", "desc": "每日巡检：超期 2 周无动作冻结后提醒上级处理", "recipients": "直属上级"},
    {"code": "OFFBOARD", "name": "离职人员名下未清零", "desc": "企微同步发现离职/停用但名下仍有未清结存或单据", "recipients": "合格直属上级优先，无人时由管理员接收"},
]
LEDGER_ALERT_KINDS: tuple[str, ...] = tuple(x["code"] for x in LEDGER_ALERT_META)
LEDGER_ALERT_LABELS: dict[str, str] = {x["code"]: x["name"] for x in LEDGER_ALERT_META}

OPS_ALERT_META: list[dict] = [
    {"code": "LOCKED_LINE", "name": "结存异常自动锁行", "desc": "每 15 分钟巡检发现结存小于 0 或大于初始量", "recipients": "系统管理员"},
    {"code": "SYNC_FAIL", "name": "金蝶 / 企微同步失败或跳过", "desc": "单据/物料/通讯录同步异常或跳过无权账号", "recipients": "系统管理员，金蝶单据同步跳过另通知领料对账员"},
    {"code": "JOB_FAIL", "name": "后台定时任务出错", "desc": "任意后台巡检步骤抛出异常", "recipients": "系统管理员"},
]
OPS_ALERT_KINDS: tuple[str, ...] = tuple(x["code"] for x in OPS_ALERT_META)
OPS_ALERT_LABELS: dict[str, str] = {x["code"]: x["name"] for x in OPS_ALERT_META}

ERP_LINK_PRESETS = [
    {"value": "/erp", "label": "金蝶单据页（/erp）"},
    {"value": "/warehouse", "label": "出入库作业页（/warehouse）"},
    {"value": "/recon", "label": "对账关账页（/recon）"},
    {"value": "/m/todos", "label": "手机端我的待办（/m/todos）"},
]
LEDGER_LINK_PRESETS = [
    {"value": "/m/todos", "label": "手机端我的待办（/m/todos）"},
    {"value": "/m/ledger", "label": "手机端领用台账（/m/ledger）"},
    {"value": "/ledger", "label": "电脑端领用台账（/ledger）"},
    {"value": "/todos", "label": "电脑端我的待办（/todos）"},
]

DEFAULT_POLICY: dict = {
    "realtime_todos": {
        "enabled": True,
        "kinds": {k: True for k in REALTIME_TODO_KINDS},
        "auto_native_todo_popup": False,
        "send_card_after_native_todo": True,
        "escalate_enabled": True,
    },
    "instant_notices": {
        "enabled": True,
        "subtypes": {k: True for k in ALL_NOTICE_CODES},
    },
    "erp_alerts": {
        "enabled": False,  # 默认关闭，彻底止住历史未绑定 ERP 单据刷屏；开启后推荐定时汇总
        "mode": "digest",  # digest 定时汇总 / realtime 实时逐条
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "outside_window_policy": "defer",
        "schedule_type": "daily_times",
        "daily_times": ["09:00", "14:00"],
        "interval_minutes": 120,
        "skip_when_empty": True,
        "only_on_change": False,
        "kinds": list(ERP_ALERT_KINDS),
        "include_escalate": True,
        "extra_user_ids": [],
        "personal_until": "",
        "personal_reason": "",
        "title_prefix": "【ERP异常】",
        "btn_text": "查看",
        "link_path": "/erp",
        "digest_max_items": 5,
        "realtime_max_per_run": 10,
    },
    "ledger_alerts": {
        "enabled": True,  # 默认开启每日汇总，避免项目结项/季初确认时逐条刷屏
        "mode": "digest",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "outside_window_policy": "defer",
        "schedule_type": "daily_times",
        "daily_times": ["09:00"],
        "interval_minutes": 240,
        "skip_when_empty": True,
        "only_on_change": False,
        "kinds": list(LEDGER_ALERT_KINDS),
        "include_escalate": True,
        "extra_user_ids": [],
        "personal_until": "",
        "personal_reason": "",
        "title_prefix": "【台账预警】",
        "btn_text": "查看",
        "link_path": "/m/todos",
        "digest_max_items": 5,
        "realtime_max_per_run": 10,
    },
    "ops_alerts": {
        "enabled": True,
        "kinds": list(OPS_ALERT_KINDS),
        "include_escalate": True,
        "weekdays": [1, 2, 3, 4, 5, 6, 7],
        "window_enabled": False,
        "window_start": "08:00",
        "window_end": "22:00",
        "outside_window_policy": "defer",
        "max_per_run": 5,
        "title_prefix": "【系统告警】",
        "btn_text": "查看",
    },
}


# ------------------------------------------------------------------ 全事件精准分类
def classify_notice_subtype(t: Todo) -> str:
    """将业务纯通知（非三级挂账）映射到稳定的通知子类型，用于精细开关控制。"""
    title = (t.title or "").strip()
    if "已超过 4 小时未审核" in title:
        return "APPROVE_REMIND_4H"
    if (
        "代您提交了领料申请" in title
        or "修改并重新提交了领料申请" in title
        or "修改了领料申请" in title
        or "代您登记了" in title
    ):
        return "PROXY_ACTION"
    if "已被领料专员退单" in title:
        return "REQ_RETURNED"
    if title.startswith("领料申请 ") and ("已通过" in title or "已驳回" in title):
        return "REQ_DECIDE"
    if "撤销了未签收领用行" in title:
        return "LINE_UNBIND"
    if "已确认接收" in title or "代您确认接收转交" in title:
        return "TRANSFER_ACCEPTED"
    if (
        "外部转交已指派给" in title
        or "已撤回转交" in title
        or "拒绝接收转交" in title
        or "代您拒绝了转交" in title
    ):
        return "TRANSFER_CHANGE"
    if "已确认长周期物料仍在使用" in title:
        return "QCONFIRM_DONE"
    if ("续期申请" in title or "改归还日申请" in title) and ("已通过" in title or "已驳回" in title):
        return "LINE_REQ_DECIDE"
    if "新领用已被冻结" in title or "已为您解冻新领用权限" in title or "未按期做季度在用确认" in title:
        return "FREEZE_STATUS"
    if "冲销已" in title or "已通过冲销修正结存" in title or "已解锁领用行" in title:
        return "REVERSAL_RESULT"
    if "设置您为代理审核人" in title or "已为您设置代理审核人" in title:
        return "DELEGATE_SET"
    return "OTHER_IMPORTANT"


def _classify_l3_escalation(t: Todo) -> tuple[str, str]:
    """根据三级挂账通知的 ref_type 与原标题归属其原业务通道与事件类型。"""
    ref_type = t.ref_type or ""
    title = t.title or ""
    if ref_type == "erpline":
        return "erp_alerts", "ERP_UNBOUND"
    if ref_type == "erpdoc":
        return "erp_alerts", "ERP_UNPOSTED"
    if ref_type == "period":
        return "erp_alerts", "CLOSE_REMIND"
    if ref_type == "jobstep":
        return "ops_alerts", "JOB_FAIL"
    if ref_type in ("job", "erpsync", "wecom_sync", "material_sync"):
        return "ops_alerts", "SYNC_FAIL"
    if ref_type == "user":
        if "冻结" in title:
            return "ledger_alerts", "UNFREEZE"
        return "ledger_alerts", "OFFBOARD"
    if ref_type == "line":
        if "结存异常已锁行" in title:
            return "ops_alerts", "LOCKED_LINE"
        if "已超过预计归还日" in title or "须全额退库" in title:
            return "ledger_alerts", "OVERDUE"
        if "到达最长期限" in title:
            return "ledger_alerts", "RENEW_REMIND"
        if "须清零" in title:
            return "ledger_alerts", "PROJECT_CLOSED"
        if "送可靠性实验" in title:
            return "ledger_alerts", "LAB_CONCLUSION"
        if "季度在用确认" in title:
            return "ledger_alerts", "QCONFIRM"
        return "realtime_todos", "SIGN"
    if ref_type == "req":
        return "realtime_todos", "ISSUE"
    if ref_type == "dictchange":
        return "realtime_todos", "DICT_APPROVE"
    if ref_type == "event":
        if "外部受让" in title:
            return "realtime_todos", "TRANSFER_ASSIGN"
        if "确认接收转交" in title:
            return "realtime_todos", "TRANSFER_CONFIRM"
        if "待核销退库" in title or "待开退料单" in title:
            return "realtime_todos", "RETURN_DOC"
        if "冲销复核" in title:
            return "realtime_todos", "REVERSAL_REVIEW"
        return "realtime_todos", "LINE_APPROVE"
    return "realtime_todos", "OTHER"


def classify_todo(t: Todo) -> tuple[str, str, bool]:
    """将任意 Todo 分类为 (channel, subkey, is_escalate)。

    channel ∈ {recon, erp_alerts, ledger_alerts, ops_alerts, realtime_todos, instant_notices}。
    """
    if recon_card.is_recon_diff_todo(t):
        return "recon", recon_card.todo_scene(t), bool(t.is_notice or (t.level or 1) >= 2)
    if t.is_notice and t.level != 2:
        if (t.title or "").startswith("【三级挂账】"):
            ch, sub = _classify_l3_escalation(t)
            return ch, sub, True
        return "instant_notices", classify_notice_subtype(t), False
    is_esc = (t.level or 1) >= 2
    kind = t.kind or ""
    if kind in ERP_ALERT_KINDS:
        return "erp_alerts", kind, is_esc
    if kind in LEDGER_ALERT_KINDS:
        return "ledger_alerts", kind, is_esc
    if kind == "MUST_RETURN":
        return "ledger_alerts", "OVERDUE", is_esc
    if kind in OPS_ALERT_KINDS:
        return "ops_alerts", kind, is_esc
    if kind in REALTIME_TODO_KINDS:
        return "realtime_todos", kind, is_esc
    return "realtime_todos", kind or "OTHER", is_esc


# ------------------------------------------------------------------ 配置校验与落库
def _normalize_digest_channel(
    src: dict | None,
    base: dict,
    *,
    allowed_kinds: tuple[str, ...],
    channel_label: str,
    strict: bool = False,
) -> dict:
    raw = src if isinstance(src, dict) else {}
    cfg = copy.deepcopy(base)
    cfg.update(recon_card.personal_settings(raw, strict))

    if "enabled" in raw:
        cfg["enabled"] = bool(raw["enabled"])
    if "mode" in raw:
        mode = str(raw["mode"] or "").strip()
        if mode in ("digest", "realtime"):
            cfg["mode"] = mode
        elif strict:
            raise BizError(f"{channel_label}：推送模式只能选择定时汇总或实时逐条")

    if "weekdays" in raw:
        cfg["weekdays"] = sorted(
            recon_card.norm_int_list(raw["weekdays"], field_label=f"{channel_label}生效星期", min_val=1, max_val=7, strict=strict)
        )
    if "window_enabled" in raw:
        cfg["window_enabled"] = bool(raw["window_enabled"])
    for field, label in (("window_start", "允许开始时间"), ("window_end", "允许结束时间")):
        if field in raw and raw[field] is not None:
            val = str(raw[field]).strip()
            if recon_card.HHMM_RE.fullmatch(val):
                cfg[field] = val
            elif strict:
                raise BizError(f"{channel_label}{label}格式不正确：{val}，应为 HH:MM")

    if "outside_window_policy" in raw:
        pol = str(raw["outside_window_policy"] or "").strip()
        if pol in ("defer", "skip"):
            cfg["outside_window_policy"] = pol
        elif strict:
            raise BizError(f"{channel_label}：非允许时段策略只能选顺延或跳过")

    if "schedule_type" in raw:
        st = str(raw["schedule_type"] or "").strip()
        if st in ("daily_times", "interval"):
            cfg["schedule_type"] = st
        elif strict:
            raise BizError(f"{channel_label}：定时方式只能选每日固定时间点或固定间隔")

    if "daily_times" in raw:
        dts = raw["daily_times"]
        if isinstance(dts, str):
            dts = [p.strip() for p in dts.split(",") if p.strip()]
        if not isinstance(dts, (list, tuple)):
            if strict:
                raise BizError(f"{channel_label}每日发送时间点格式不正确")
            dts = []
        clean_times: list[str] = []
        for t_str in dts:
            s = str(t_str or "").strip()
            if not s:
                continue
            if not recon_card.HHMM_RE.fullmatch(s):
                if strict:
                    raise BizError(f"{channel_label}时间点格式不正确：{s}，应为 HH:MM")
                continue
            if s not in clean_times:
                clean_times.append(s)
        clean_times.sort()
        if strict and len(clean_times) > 12:
            raise BizError(f"{channel_label}每日发送时间点最多设置 12 个")
        cfg["daily_times"] = clean_times[:12]

    if "interval_minutes" in raw:
        try:
            iv = int(raw["interval_minutes"])
        except (TypeError, ValueError):
            if strict:
                raise BizError(f"{channel_label}推送间隔格式不正确") from None
            iv = base["interval_minutes"]
        if iv in recon_card.INTERVALS:
            cfg["interval_minutes"] = iv
        elif strict:
            raise BizError(f"{channel_label}推送间隔只能选 {'、'.join(str(i) for i in recon_card.INTERVALS)} 分钟")

    if "skip_when_empty" in raw:
        cfg["skip_when_empty"] = bool(raw["skip_when_empty"])
    if "only_on_change" in raw:
        cfg["only_on_change"] = bool(raw["only_on_change"])
    if "include_escalate" in raw:
        cfg["include_escalate"] = bool(raw["include_escalate"])
    if "kinds" in raw:
        cfg["kinds"] = recon_card.norm_str_list(raw["kinds"], allowed=allowed_kinds, field_label=f"{channel_label}事件类型", strict=strict)
    if "extra_user_ids" in raw:
        cfg["extra_user_ids"] = recon_card.norm_int_list(raw["extra_user_ids"], field_label=f"{channel_label}额外抄送人", min_val=1, strict=strict)

    if "title_prefix" in raw and raw["title_prefix"] is not None:
        prefix = str(raw["title_prefix"]).strip()
        if strict and len(prefix) > 20:
            raise BizError(f"{channel_label}卡片标题前缀不能超过 20 个字")
        cfg["title_prefix"] = prefix[:20]

    if "btn_text" in raw and raw["btn_text"] is not None:
        btn = str(raw["btn_text"]).strip()
        if strict and (not btn or len(btn) > 8):
            raise BizError(f"{channel_label}按钮文案须为 1~8 个字")
        cfg["btn_text"] = (btn or "查看")[:8]

    if "link_path" in raw and raw["link_path"] is not None:
        lp = str(raw["link_path"]).strip()
        if strict and (not lp or not lp.startswith("/") or lp.startswith("//") or len(lp) > 120):
            raise BizError(f"{channel_label}跳转路径必须以单个 / 开头，且不超过 120 个字符")
        if lp.startswith("/") and not lp.startswith("//"):
            cfg["link_path"] = lp[:120]

    for field, label, lo, hi in (
        ("digest_max_items", "汇总明细上限", 1, 20),
        ("realtime_max_per_run", "实时单批上限", 1, 100),
    ):
        if field in raw and raw[field] is not None:
            try:
                val = int(raw[field])
            except (TypeError, ValueError):
                if strict:
                    raise BizError(f"{channel_label}{label}必须为整数") from None
                val = base[field]
            if val < lo or val > hi:
                if strict:
                    raise BizError(f"{channel_label}{label}须在 {lo}~{hi} 之间")
                val = max(lo, min(hi, val))
            cfg[field] = val

    if strict:
        if not cfg["weekdays"]:
            raise BizError(f"{channel_label}：请至少勾选 1 个生效星期")
        if cfg["schedule_type"] == "daily_times" and not cfg["daily_times"]:
            raise BizError(f"{channel_label}：选择每天固定时间点时，请至少设置 1 个时间点")
        if cfg["enabled"] and not cfg["kinds"]:
            raise BizError(f"{channel_label}：开启推送时，请至少勾选 1 项事件类型")

    return cfg


def normalize_policy(raw: dict | None, *, strict: bool = False) -> dict:
    """规范化全局推送策略配置；strict=True 时对非法项抛中文 BizError。"""
    src = raw if isinstance(raw, dict) else {}
    cfg = copy.deepcopy(DEFAULT_POLICY)

    # 1. realtime_todos
    rt = src.get("realtime_todos")
    if isinstance(rt, dict):
        if "enabled" in rt:
            cfg["realtime_todos"]["enabled"] = bool(rt["enabled"])
        if "auto_native_todo_popup" in rt:
            cfg["realtime_todos"]["auto_native_todo_popup"] = bool(rt["auto_native_todo_popup"])
        if "send_card_after_native_todo" in rt:
            cfg["realtime_todos"]["send_card_after_native_todo"] = bool(rt["send_card_after_native_todo"])
        if "escalate_enabled" in rt:
            cfg["realtime_todos"]["escalate_enabled"] = bool(rt["escalate_enabled"])
        if isinstance(rt.get("kinds"), dict):
            for k in REALTIME_TODO_KINDS:
                if k in rt["kinds"]:
                    cfg["realtime_todos"]["kinds"][k] = bool(rt["kinds"][k])
    elif rt is not None and strict:
        raise BizError("实时业务待办配置格式不正确")

    # 2. instant_notices
    nt = src.get("instant_notices")
    if isinstance(nt, dict):
        if "enabled" in nt:
            cfg["instant_notices"]["enabled"] = bool(nt["enabled"])
        if isinstance(nt.get("subtypes"), dict):
            for k in ALL_NOTICE_CODES:
                if k in nt["subtypes"]:
                    cfg["instant_notices"]["subtypes"][k] = bool(nt["subtypes"][k])
    elif nt is not None and strict:
        raise BizError("即时业务通知配置格式不正确")

    # 3. erp_alerts & 4. ledger_alerts
    cfg["erp_alerts"] = _normalize_digest_channel(
        src.get("erp_alerts"),
        DEFAULT_POLICY["erp_alerts"],
        allowed_kinds=ERP_ALERT_KINDS,
        channel_label="ERP 单据异常",
        strict=strict,
    )
    cfg["ledger_alerts"] = _normalize_digest_channel(
        src.get("ledger_alerts"),
        DEFAULT_POLICY["ledger_alerts"],
        allowed_kinds=LEDGER_ALERT_KINDS,
        channel_label="台账周期预警",
        strict=strict,
    )

    # 5. ops_alerts
    ops = src.get("ops_alerts")
    if isinstance(ops, dict):
        oc = cfg["ops_alerts"]
        if "enabled" in ops:
            oc["enabled"] = bool(ops["enabled"])
        if "include_escalate" in ops:
            oc["include_escalate"] = bool(ops["include_escalate"])
        if "kinds" in ops:
            oc["kinds"] = recon_card.norm_str_list(ops["kinds"], allowed=OPS_ALERT_KINDS, field_label="运维告警事件类型", strict=strict)
        if "weekdays" in ops:
            oc["weekdays"] = sorted(
                recon_card.norm_int_list(ops["weekdays"], field_label="运维告警生效星期", min_val=1, max_val=7, strict=strict)
            )
        if "window_enabled" in ops:
            oc["window_enabled"] = bool(ops["window_enabled"])
        for field, label in (("window_start", "允许开始时间"), ("window_end", "允许结束时间")):
            if field in ops and ops[field] is not None:
                val = str(ops[field]).strip()
                if recon_card.HHMM_RE.fullmatch(val):
                    oc[field] = val
                elif strict:
                    raise BizError(f"系统运维告警{label}格式不正确：{val}，应为 HH:MM")
        if "outside_window_policy" in ops:
            pol = str(ops["outside_window_policy"] or "").strip()
            if pol in ("defer", "skip"):
                oc["outside_window_policy"] = pol
            elif strict:
                raise BizError("系统运维告警非允许时段策略只能选顺延或跳过")
        if "max_per_run" in ops and ops["max_per_run"] is not None:
            try:
                val = int(ops["max_per_run"])
            except (TypeError, ValueError):
                if strict:
                    raise BizError("系统运维告警单批上限必须为整数") from None
                val = DEFAULT_POLICY["ops_alerts"]["max_per_run"]
            if val < 1 or val > 50:
                if strict:
                    raise BizError("系统运维告警单批上限须在 1~50 之间")
                val = max(1, min(50, val))
            oc["max_per_run"] = val
        if "title_prefix" in ops and ops["title_prefix"] is not None:
            prefix = str(ops["title_prefix"]).strip()
            if strict and len(prefix) > 20:
                raise BizError("系统运维告警标题前缀不能超过 20 个字")
            oc["title_prefix"] = prefix[:20]
        if "btn_text" in ops and ops["btn_text"] is not None:
            btn = str(ops["btn_text"]).strip()
            if strict and (not btn or len(btn) > 8):
                raise BizError("系统运维告警按钮文案须为 1~8 个字")
            oc["btn_text"] = (btn or "查看")[:8]
        if strict:
            if not oc["weekdays"]:
                raise BizError("系统运维告警：请至少勾选 1 个生效星期")
            if oc["enabled"] and not oc["kinds"]:
                raise BizError("系统运维告警：开启时请至少勾选 1 项告警类型")
    elif ops is not None and strict:
        raise BizError("系统运维告警配置格式不正确")

    return cfg


async def get_policy(db: AsyncSession) -> dict:
    """读取全局消息卡推送策略；未配置时返回安全默认值（ERP 单据异常默认关闭、台账预警默认每日汇总）。"""
    row = await db.get(SysSetting, POLICY_KEY)
    if row is None or not (row.value or "").strip():
        return copy.deepcopy(DEFAULT_POLICY)
    try:
        loaded = json.loads(row.value)
    except ValueError:
        return copy.deepcopy(DEFAULT_POLICY)
    return normalize_policy(loaded, strict=False)


async def save_policy(db: AsyncSession, user_id: int, raw: dict) -> dict:
    """校验并保存全局消息卡策略到 sys_setting。"""
    cfg = normalize_policy(raw, strict=True)
    all_uids = sorted(
        set(cfg["erp_alerts"]["extra_user_ids"]) | set(cfg["ledger_alerts"]["extra_user_ids"])
    )
    if all_uids:
        existing_ids = set((await db.scalars(select(User.id).where(User.id.in_(all_uids)))).all())
        missing = [i for i in all_uids if i not in existing_ids]
        if missing:
            raise BizError(f"指定的抄送人员不存在（ID：{', '.join(str(i) for i in missing)}）")

    payload = json.dumps(cfg, ensure_ascii=False)
    row = await db.get(SysSetting, POLICY_KEY)
    if row is None:
        db.add(SysSetting(key=POLICY_KEY, value=payload, updated_by=user_id))
    else:
        row.value = payload
        row.updated_by = user_id
        row.updated_at = clock.now()
    await db.flush()
    return cfg


# ------------------------------------------------------------------ 单条待办动作判定
async def _user_can_receive_card(db: AsyncSession, user_id: int) -> bool:
    u = await db.get(User, user_id)
    return bool(u and u.active and is_single_userid(u.wecom_userid) and not await is_clearing(db, u))


async def _copy_filter(db: AsyncSession, channel: str, users: list[User], tasks: list[Todo]):
    """抄送不授予任何权限。只查当前批次涉及的台账行，复用台账可见范围。"""
    if channel == "erp_alerts":
        return lambda u, t: has_perm(u, "recon:close" if t.ref_type == "period" else "erp:view")
    scope = {u.id: await visible_user_ids(db, u) for u in users}
    line_ids = {t.ref_id for t in tasks if t.ref_type == "line"}
    lines = {}
    if line_ids and any(ids is not None for ids in scope.values()):
        rows = await db.execute(select(LedgerLine.id, LedgerLine.holder_id, LedgerLine.user_id).where(
            LedgerLine.id.in_(line_ids), LedgerLine.voided.is_(False),
        ))
        lines = {lid: (holder, applicant) for lid, holder, applicant in rows}
    subject_ids = {t.ref_id for t in tasks if t.ref_type == "user"}
    managers = dict((await db.execute(select(User.id, User.manager_id).where(User.id.in_(subject_ids)))).all()) if subject_ids else {}

    def allowed(u: User, task: Todo) -> bool:
        if task.ref_type == "user":
            return (task.ref_id in managers and
                    (managers[task.ref_id] == u.id or has_perm(u, "team:unfreeze")))
        ids = scope.get(u.id)
        return task.ref_type == "line" and (ids is None or any(
            uid in ids for uid in lines.get(task.ref_id, ())
        ))

    return allowed


async def _has_managed_recipient(db: AsyncSession, cfg: dict, t: Todo) -> bool:
    if await _user_can_receive_card(db, t.user_id):
        return True
    extra_ids = recon_card.personal_ids(cfg)
    if extra_ids:
        users = await _resolve_active_users(db, extra_ids)
        can_copy = await _copy_filter(db, classify_todo(t)[0], users, [t])
        return any(is_single_userid(u.wecom_userid) and can_copy(u, t) for u in users)
    return False


def todo_matches_managed_channel(cfg: dict, subkey: str, is_esc: bool) -> bool:
    if is_esc and not cfg.get("include_escalate", True):
        return False
    return subkey in set(cfg.get("kinds") or [])


async def auto_native_todo_popup_enabled(db: AsyncSession, *, policy: dict | None = None) -> bool:
    """是否允许在企微客户端提交业务后自动唤起 ww.createTodo 确认弹窗（默认关闭，改走静默应用消息卡片）。"""
    pol = policy if policy is not None else await get_policy(db)
    rt = pol.get("realtime_todos") or {}
    return bool(rt.get("enabled", True) and rt.get("auto_native_todo_popup", False))


async def todo_card_action(
    db: AsyncSession,
    t: Todo,
    *,
    policy: dict | None = None,
    recon_cfg: dict | None = None,
    after_native_bind: bool = False,
    now: datetime | None = None,
) -> str:
    """判定一条 Todo 对应的企微消息卡动作：SEND / WAIT / SKIP。"""
    ch, subkey, is_esc = classify_todo(t)
    if ch == "recon":
        return await recon_card.realtime_action(db, t, cfg=recon_cfg, now=now)

    pol = policy if policy is not None else await get_policy(db)

    if ch == "realtime_todos":
        rt = pol["realtime_todos"]
        if not rt.get("enabled", True):
            return "SKIP"
        if after_native_bind and not rt.get("send_card_after_native_todo", True):
            return "SKIP"
        if is_esc and not rt.get("escalate_enabled", True):
            return "SKIP"
        if subkey in rt.get("kinds", {}) and not rt["kinds"][subkey]:
            return "SKIP"
        return "SEND" if await _user_can_receive_card(db, t.user_id) else "SKIP"

    if ch == "instant_notices":
        nt = pol["instant_notices"]
        if not nt.get("enabled", True):
            return "SKIP"
        if subkey in nt.get("subtypes", {}) and not nt["subtypes"][subkey]:
            return "SKIP"
        return "SEND" if await _user_can_receive_card(db, t.user_id) else "SKIP"

    if ch in ("erp_alerts", "ledger_alerts"):
        cc = pol[ch]
        if not cc.get("enabled") or cc.get("mode") != "realtime":
            return "SKIP"
        if not todo_matches_managed_channel(cc, subkey, is_esc):
            return "SKIP"
        if not await _has_managed_recipient(db, cc, t):
            return "SKIP"
        if recon_card.is_in_window(cc, now):
            return "SEND"
        return "WAIT" if cc.get("outside_window_policy") == "defer" else "SKIP"

    if ch == "ops_alerts":
        oc = pol["ops_alerts"]
        if not oc.get("enabled"):
            return "SKIP"
        if not todo_matches_managed_channel(oc, subkey, is_esc):
            return "SKIP"
        if not await _user_can_receive_card(db, t.user_id):
            return "SKIP"
        if recon_card.is_in_window(oc, now):
            return "SEND"
        return "WAIT" if oc.get("outside_window_policy") == "defer" else "SKIP"

    return "SEND" if await _user_can_receive_card(db, t.user_id) else "SKIP"


async def clear_suppressed_queue(db: AsyncSession, *, draft: dict | None = None) -> dict:
    """未传草稿时清理队列，传草稿时复用同一判断只读试算。"""
    if draft is not None:
        raw = draft["policy"] if isinstance(draft.get("policy"), dict) else draft
        pol = normalize_policy(raw, strict=True)
        rcfg = (recon_card.normalize_config(draft["recon"], strict=True)
                if isinstance(draft.get("recon"), dict) else await recon_card.get_config(db))
    else:
        pol = await get_policy(db)
        rcfg = await recon_card.get_config(db)
    now = clock.now()
    cleared = 0
    deferred = 0
    by_channel: dict[str, int] = {}
    rows = list((await db.scalars(select(Todo).where(Todo.push_state.in_(("PENDING", "WAIT"))))).all())
    for t in rows:
        ch, _, _ = classify_todo(t)
        act = await todo_card_action(db, t, policy=pol, recon_cfg=rcfg, now=now)
        if act == "SKIP":
            if draft is None:
                t.push_state = None
            cleared += 1
            by_channel[ch] = by_channel.get(ch, 0) + 1
        elif t.push_state == "PENDING" and act == "WAIT":
            if draft is None:
                t.push_state = "WAIT"
            deferred += 1
    if draft is None:
        await db.flush()
    return {"cleared": cleared, "deferred": deferred, "by_channel": by_channel}


# ------------------------------------------------------------------ 受控通道实时发送与折叠防刷屏
_KIND_LABELS: dict[str, str] = {
    **ERP_ALERT_LABELS,
    **LEDGER_ALERT_LABELS,
    **OPS_ALERT_LABELS,
    "NOTICE": "通知",
}

_CHANNEL_FOLD_LABEL: dict[str, str] = {
    "erp_alerts": "ERP 异常提醒",
    "ledger_alerts": "台账预警提醒",
    "ops_alerts": "系统运维告警",
}


def _todo_link_url(channel: str, cfg: dict, t: Todo) -> str:
    if t.is_notice and (t.level == 2 or t.title.startswith("【三级挂账】")):
        return recon_card.card_url("/m/todos")
    if channel == "ops_alerts":
        path = f"/m/line/{t.ref_id}" if (t.ref_type == "line" and t.ref_id) else "/m/todos"
        return recon_card.card_url(path)
    return recon_card.card_url(cfg.get("link_path") or ("/erp" if channel == "erp_alerts" else "/m/todos"))


def _managed_realtime_card(cfg: dict, t: Todo, subkey: str, is_esc: bool) -> tuple[str, str]:
    head = "二级督办" if t.level == 2 else "三级挂账" if t.is_notice else _KIND_LABELS.get(subkey, "提醒")
    lines = [f"{head} · {t.created_at:%m-%d %H:%M}"]
    if t.due_at:
        lines.append(f"请在 {t.due_at:%m-%d %H:%M} 前处理")
    if is_esc:
        lines.append("已升级")
    if not t.is_notice:
        lines.append("已同步企微待办，点击直接进入系统处理" if t.wecom_todo_id else "点击直接进入系统处理")
    return recon_card.prefixed_title(cfg.get("title_prefix") or "", t.title), "\n".join(lines)[:250]


async def send_managed_realtime_todos(
    db: AsyncSession,
    channel: str,
    todos: list[Todo],
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """发送一批 erp_alerts / ledger_alerts / ops_alerts 实时消息卡（支持时段顺延与按人折叠防刷屏）。"""
    stats = {"sent": 0, "failed": 0}
    if not todos:
        return stats
    pol = await get_policy(db)
    cfg = pol[channel]
    now = clock.now()

    is_ops = channel == "ops_alerts"
    if not cfg.get("enabled") or (not is_ops and cfg.get("mode") != "realtime"):
        for t in todos:
            t.push_state = None
        await db.flush()
        return stats

    eligible: list[tuple[Todo, str, bool]] = []
    for t in todos:
        if t.state != "OPEN" and (not t.is_notice or t.level == 2 or (t.ref_type == "erpline" and t.title.startswith("【三级挂账】"))):
            t.push_state = None
            continue
        _, subkey, is_esc = classify_todo(t)
        if not todo_matches_managed_channel(cfg, subkey, is_esc):
            t.push_state = None
            continue
        eligible.append((t, subkey, is_esc))

    if not eligible:
        await db.flush()
        return stats

    if not recon_card.is_in_window(cfg, now):
        pol_out = cfg.get("outside_window_policy") or "defer"
        for t, _, _ in eligible:
            t.push_state = "WAIT" if pol_out == "defer" else None
        await db.flush()
        return stats

    extra_ids = set(recon_card.personal_ids(cfg)) if not is_ops else set()
    ids = ({t.user_id for t, _, _ in eligible} | extra_ids) & await eligible_ids(db)
    users = {
        u.id: u for u in await db.scalars(select(User).where(User.id.in_(ids), User.active.is_(True)))
        if is_single_userid(u.wecom_userid)
    }
    extra_ids.intersection_update(users)
    can_copy = await _copy_filter(db, channel, [users[uid] for uid in extra_ids], [t for t, _, _ in eligible])
    parents = await escalation.sources(db, (t for t, _, _ in eligible))
    groups: dict[tuple, tuple[str, bool, list[Todo]]] = {}
    for t, subkey, is_esc in eligible:
        key = escalation.group_key(t, parents, by_person=not extra_ids)
        groups.setdefault(key, (subkey, is_esc, []))[2].append(t)

    receipts = RealtimeBatch()
    await receipts.load(db, (t for t, _, _ in eligible))
    by_wx: dict[str, list[tuple[Todo, str, bool, list[Todo]]]] = {}
    for subkey, is_esc, group in groups.values():
        copies = {uid for uid in extra_ids if can_copy(users[uid], group[0])}
        targets = copies | {t.user_id for t in group if t.user_id in users}
        if not targets:
            for t in group:
                t.push_state = None
        for uid in sorted(targets):
            affected = escalation.for_recipient(group, uid, copies)
            affected = receipts.pending(users[uid].wecom_userid, affected)
            if affected:
                by_wx.setdefault(users[uid].wecom_userid, []).append((affected[0], subkey, is_esc, affected))

    if not by_wx:
        await receipts.finish(db)
        return stats

    btn = cfg.get("btn_text") or "查看"
    cap_key = "max_per_run" if is_ops else "realtime_max_per_run"
    cap = max(1, int(cfg.get(cap_key) or 5))
    prefix = cfg.get("title_prefix") or ""
    fold_label = _CHANNEL_FOLD_LABEL.get(channel, "待处理提醒")
    default_url = recon_card.card_url(
        "/m/todos" if is_ops else (cfg.get("link_path") or ("/erp" if channel == "erp_alerts" else "/m/todos"))
    )

    own = client is None
    client = client or client_factory()
    try:
        for wx_uid, items in by_wx.items():
            if len(items) > cap:
                singles = items[: cap - 1]
                folded = items[cap - 1 :]
            else:
                singles = items
                folded = []

            for rep, subkey, is_esc, affected in singles:
                title, desc = _managed_realtime_card(cfg, rep, subkey, is_esc)
                title, desc = escalation.merged_card(affected, parents, title, desc, prefix)
                url = _todo_link_url(channel, cfg, rep)
                try:
                    await recon_card.send_card_message(client, [wx_uid], title, desc, url, btntxt=btn)
                    receipts.success(wx_uid, affected)
                    stats["sent"] += 1
                except WeComError as e:
                    stats["failed"] += 1
                    receipts.failure(affected)
                    log.warning("push %s todo %s to %s failed: %s", channel, rep.id, wx_uid, e)

            if folded:
                folded_todos = [t for _, _, _, aff in folded for t in aff]
                fold_title = recon_card.prefixed_title(prefix, f"另有 {len(folded)} 条{fold_label}待处理")
                lines = [f"{fold_label} · {now:%m-%d %H:%M}"]
                for idx, (rep, _, _, affected) in enumerate(folded[:3], start=1):
                    lines.append(f"{idx}. {escalation.folded_line(affected, parents)}")
                if len(folded) > 3:
                    lines.append(f"……共 {len(folded)} 条，点击进入系统查看全部")
                else:
                    lines.append("点击进入系统查看全部")
                try:
                    await recon_card.send_card_message(
                        client,
                        [wx_uid],
                        fold_title,
                        "\n".join(lines)[:250],
                        default_url,
                        btntxt=btn,
                    )
                    receipts.success(wx_uid, folded_todos)
                    stats["sent"] += 1
                except WeComError as e:
                    stats["failed"] += 1
                    receipts.failure(folded_todos)
                    log.warning("push folded %s todos to %s failed: %s", channel, wx_uid, e)
    finally:
        if own:
            await client.close()

    await receipts.finish(db)
    return stats


async def flush_deferred(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """每 15 分钟巡检：补发 erp_alerts / ledger_alerts / ops_alerts 的时段外顺延（WAIT）消息卡。"""
    pol = await get_policy(db)
    now = clock.now()
    buckets: dict[str, list[Todo]] = {"erp_alerts": [], "ledger_alerts": [], "ops_alerts": []}
    async def has_copies(t: Todo) -> bool:
        channel, _, _ = classify_todo(t)
        return bool(pol.get(channel, {}).get("extra_user_ids"))

    for t in await escalation.read_batch(db, "WAIT", has_copies=has_copies):
        ch, _, _ = classify_todo(t)
        if ch in buckets:
            buckets[ch].append(t)

    total = {"sent": 0, "failed": 0, "cleared": 0, "deferred": 0}
    for ch, rows in buckets.items():
        if not rows:
            continue
        cfg = pol[ch]
        is_ops = ch == "ops_alerts"
        if not cfg.get("enabled") or (not is_ops and cfg.get("mode") != "realtime"):
            for t in rows:
                t.push_state = None
            total["cleared"] += len(rows)
            continue
        if not recon_card.is_in_window(cfg, now):
            total["deferred"] += len(rows)
            continue
        res = await send_managed_realtime_todos(db, ch, rows, client=client, client_factory=client_factory)
        total["sent"] += res["sent"]
        total["failed"] += res["failed"]
    await db.flush()
    return total


# ------------------------------------------------------------------ 定时汇总引擎（erp_alerts / ledger_alerts）
async def _job(db: AsyncSession, channel: str) -> JobState:
    name = DIGEST_JOB_BY_CHANNEL[channel]
    return await get_job(db, name) or JobState(name=name)


async def _resolve_active_users(db: AsyncSession, user_ids: list[int]) -> list[User]:
    if not user_ids:
        return []
    ids = set(user_ids) & await eligible_ids(db)
    return list((await db.scalars(select(User).where(User.id.in_(ids), User.active.is_(True)).order_by(User.id))).all())


async def build_channel_digest_payload(db: AsyncSession, channel: str, cfg: dict) -> dict:
    """聚合 erp_alerts 或 ledger_alerts 当前未处理待办，生成按人合并的汇总消息卡列表（纯只读）。"""
    if channel not in DIGEST_JOB_BY_CHANNEL:
        raise BizError(f"不支持汇总的通道：{channel}")
    now = clock.now()
    labels = ERP_ALERT_LABELS if channel == "erp_alerts" else LEDGER_ALERT_LABELS

    matched: list[tuple[Todo, str, bool]] = []
    for t in (await db.scalars(select(Todo).where(Todo.state == "OPEN").order_by(Todo.id.desc()))).all():
        ch, subkey, is_esc = classify_todo(t)
        if ch != channel:
            continue
        if not todo_matches_managed_channel(cfg, subkey, is_esc):
            continue
        matched.append((t, subkey, is_esc))

    sig_obj = sorted((t.id, t.user_id, subkey, t.level, t.is_notice) for t, subkey, _ in matched)
    signature = hashlib.sha1(json.dumps(sig_obj, separators=(",", ":")).encode()).hexdigest()[:16]

    extras = set(recon_card.personal_ids(cfg))
    user_cache = {u.id: u for u in await _resolve_active_users(db, list(extras | {t.user_id for t, _, _ in matched}))}
    extra_users = [u for u in user_cache.values() if u.id in extras]
    can_copy = await _copy_filter(db, channel, extra_users, [t for t, _, _ in matched])
    per_user: dict[int, list[tuple[Todo, str, bool]]] = {}
    per_user_seen_key: dict[int, set[tuple]] = {}

    def _add_item(u: User, item: tuple[Todo, str, bool]) -> None:
        t, subkey, is_esc = item
        dedupe_key = (subkey, t.ref_type, t.ref_id, t.level, t.is_notice)
        seen = per_user_seen_key.setdefault(u.id, set())
        if dedupe_key in seen:
            return
        seen.add(dedupe_key)
        user_cache[u.id] = u
        per_user.setdefault(u.id, []).append(item)

    by_kind_counts: dict[str, int] = {}
    uniq_items: set[tuple] = set()
    escalate_count = 0

    for item in matched:
        t, subkey, is_esc = item
        uk = (subkey, t.ref_type, t.ref_id, t.level, t.is_notice)
        if uk not in uniq_items:
            uniq_items.add(uk)
            by_kind_counts[subkey] = by_kind_counts.get(subkey, 0) + 1
            if is_esc:
                escalate_count += 1
        u = user_cache.get(t.user_id)
        if u and u.active:
            _add_item(u, item)
        for eu in extra_users:
            if can_copy(eu, t):
                _add_item(eu, item)

    # 无待处理事项且关闭「无异常跳过」时：erp_alerts 发给默认岗位+抄送人，ledger_alerts 仅发抄送人避免全员打扰
    if not matched and not cfg.get("skip_when_empty", True):
        fallback_users: dict[int, User] = {u.id: u for u in extra_users
                                          if channel != "erp_alerts" or has_perm(u, "erp:view")}
        if channel == "erp_alerts":
            kinds_set = set(cfg.get("kinds") or [])
            if kinds_set & {"ERP_UNBOUND", "ERP_UNPOSTED"}:
                for u in await users_with_role(db, "KEEPER"):
                    fallback_users[u.id] = u
            if "CLOSE_REMIND" in kinds_set:
                for u in await users_with_role(db, "FINANCE"):
                    fallback_users[u.id] = u
        for u in fallback_users.values():
            user_cache[u.id] = u
            per_user.setdefault(u.id, [])

    url = recon_card.card_url(cfg.get("link_path") or ("/erp" if channel == "erp_alerts" else "/m/todos"))
    prefix = cfg.get("title_prefix") or ""
    btn = cfg.get("btn_text") or "查看"
    max_items = max(1, int(cfg.get("digest_max_items") or 5))
    noun = "ERP 异常" if channel == "erp_alerts" else "台账预警"
    ok_noun = "ERP 单据正常" if channel == "erp_alerts" else "台账状态正常"

    messages: list[dict] = []
    signatures: dict[str, str] = {}
    unlinked: list[dict] = []
    seen_wx: set[str] = set()

    for uid in sorted(per_user):
        u = user_cache[uid]
        if not u.active:
            continue
        if not is_single_userid(u.wecom_userid):
            unlinked.append({"user_id": u.id, "user_name": u.name, "username": u.username})
            continue
        if u.wecom_userid in seen_wx:
            continue
        seen_wx.add(u.wecom_userid)

        items = per_user[uid]
        signatures[str(uid)] = recipient_signature(u.wecom_userid, [
            (t.id, subkey, t.ref_type, t.ref_id, t.level, t.is_notice, t.title)
            for t, subkey, _ in items
        ])
        if not items:
            title = recon_card.prefixed_title(prefix, f"{ok_noun}（{now:%m-%d %H:%M} 无待处理项）")
            desc = f"截至 {now:%Y-%m-%d %H:%M}，当前无符合条件的待处理{noun}。\n点击进入系统查看详情。"
            item_count = 0
        else:
            title = recon_card.prefixed_title(prefix, f"待处理{noun}汇总（共 {len(items)} 条）")
            kc: dict[str, int] = {}
            esc_n = 0
            for _, subkey, is_esc in items:
                if is_esc:
                    esc_n += 1
                else:
                    kc[subkey] = kc.get(subkey, 0) + 1
            parts = [f"{labels.get(k, k)} {c} 条" for k, c in kc.items()]
            if esc_n:
                parts.append(f"升级督办 {esc_n} 条")
            lines = [f"{' · '.join(parts)}（{now:%m-%d %H:%M}）"]
            for idx, (t, subkey, is_esc) in enumerate(items[:max_items], start=1):
                tag = "升级" if is_esc else labels.get(subkey, subkey).split("（")[0]
                lines.append(f"{idx}. [{tag}] {(t.title or '')[:34]}")
            if len(items) > max_items:
                lines.append(f"……另有 {len(items) - max_items} 条，点击进入系统处理")
            else:
                lines.append("点击直接进入系统处理")
            desc = "\n".join(lines)[:250]
            item_count = len(items)

        messages.append({
            "user_id": u.id,
            "user_name": u.name,
            "wecom_userid": u.wecom_userid,
            "title": title,
            "description": desc,
            "url": url,
            "btn_text": btn,
            "item_count": item_count,
        })

    return {
        "channel": channel,
        "matched_items": len(uniq_items),
        "todo_rows": len(matched),
        "by_kind": by_kind_counts,
        "escalate_count": escalate_count,
        "signature": signature,
        "_recipient_signatures": signatures,
        "messages": messages,
        "unlinked_recipients": unlinked,
    }


async def preview_channel_digest(db: AsyncSession, channel: str, draft_config: dict | None = None,
                                 *, reviewer_id: int | None = None) -> dict:
    """预览 erp_alerts 或 ledger_alerts 的汇总卡片效果（不发企微、不落库）。"""
    if channel == "recon":
        return await recon_card.preview_digest(db, draft_config=draft_config, reviewer_id=reviewer_id)
    if channel not in DIGEST_JOB_BY_CHANNEL:
        raise BizError(f"不支持预览的通道：{channel}")
    if draft_config is not None:
        base = DEFAULT_POLICY[channel]
        allowed = ERP_ALERT_KINDS if channel == "erp_alerts" else LEDGER_ALERT_KINDS
        label = "ERP 单据异常" if channel == "erp_alerts" else "台账周期预警"
        cfg = _normalize_digest_channel(draft_config, base, allowed_kinds=allowed, channel_label=label, strict=True)
    else:
        cfg = (await get_policy(db))[channel]
    from .send_review import review_fields
    payload = await build_channel_digest_payload(db, channel, cfg)
    skip_reason = None
    if payload["matched_items"] == 0 and cfg.get("skip_when_empty", True):
        skip_reason = "当前无符合条件的待处理事项（已开启「无事项跳过」）"
    elif not payload["messages"]:
        skip_reason = "没有可推送的企微接收人（请检查待办责任人/抄送人及企微账号绑定）"
    return {
        "configured": settings.wecom_enabled,
        "channel": channel,
        **review_fields(channel, cfg, payload, reviewer_id),
        "matched_items": payload["matched_items"],
        "by_kind": payload["by_kind"],
        "escalate_count": payload["escalate_count"],
        "recipient_count": len(payload["messages"]),
        "skip_reason": skip_reason,
        "messages": payload["messages"],
        "unlinked_recipients": payload["unlinked_recipients"],
    }


async def send_channel_digest(
    db: AsyncSession,
    channel: str,
    *,
    force: bool = False,
    draft_config: dict | None = None,
    confirm_token: str | None = None,
    client: WeComClient | None = None,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict | None:
    """发送 erp_alerts / ledger_alerts 定时汇总消息卡（force=True 为手动立即发送一次）。"""
    if channel == "recon":
        return await recon_card.send_digest(
            db, force=force, draft_config=draft_config, confirm_token=confirm_token,
            client=client, client_factory=client_factory,
        )
    if channel not in DIGEST_JOB_BY_CHANNEL:
        raise BizError(f"不支持发送汇总的通道：{channel}")
    if not settings.wecom_enabled:
        if force:
            raise BizError("未配置企业微信（请先在 .env 填写 WECOM_CORP_ID、WECOM_AGENT_ID、WECOM_SECRET）")
        return None

    if draft_config is not None:
        base = DEFAULT_POLICY[channel]
        allowed = ERP_ALERT_KINDS if channel == "erp_alerts" else LEDGER_ALERT_KINDS
        label = "ERP 单据异常" if channel == "erp_alerts" else "台账周期预警"
        cfg = _normalize_digest_channel(draft_config, base, allowed_kinds=allowed, channel_label=label, strict=True)
    else:
        cfg = (await get_policy(db))[channel]

    jr = await _job(db, channel)
    now = clock.now()

    slot: str | None = None
    if not force:
        if not cfg.get("enabled") or cfg.get("mode") != "digest":
            return {"skipped": "未开启定时汇总推送"}
        slot = recon_card.due_digest_slot(cfg, jr, now)
        if slot is None:
            return {"skipped": "未到定时推送时间"}

    payload = await build_channel_digest_payload(db, channel, cfg)
    return await deliver_digest(
        db, channel, cfg, payload, job=jr, slot=slot, now=now, interval_slack=recon_card.INTERVAL_SLACK,
        force=force, confirm_token=confirm_token, client=client, client_factory=client_factory,
        send_card=recon_card.send_card_message,
    )


async def run_scheduled_jobs(
    db: AsyncSession,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict | None:
    """每 15 分钟调度入口：补发受控通道顺延卡片 + 执行 ERP 异常与台账预警定时汇总。"""
    if not settings.wecom_enabled:
        return None
    out: dict = {}
    deferred = await flush_deferred(db, client_factory=client_factory)
    if deferred.get("sent") or deferred.get("failed") or deferred.get("cleared") or deferred.get("deferred"):
        out["deferred"] = deferred
    pol = await get_policy(db)
    for ch in ("erp_alerts", "ledger_alerts"):
        cfg = pol[ch]
        if cfg.get("enabled") and cfg.get("mode") == "digest":
            out[ch] = await send_channel_digest(db, ch, force=False, client_factory=client_factory)
    return out or None


# ------------------------------------------------------------------ 总控台聚合读写接口
async def _channel_runtime(db: AsyncSession, channel: str, cfg: dict, open_by_sub: dict[str, int], pending: int, wait: int) -> dict:
    jr = await get_job(db, DIGEST_JOB_BY_CHANNEL[channel]) if channel in DIGEST_JOB_BY_CHANNEL else None
    last_result = None
    if jr and jr.last_result:
        try:
            last_result = json.loads(jr.last_result)
        except ValueError:
            last_result = None
    nxt = recon_card.next_digest_run(cfg, jr) if channel in DIGEST_JOB_BY_CHANNEL else None
    return {
        "in_window_now": recon_card.is_in_window(cfg),
        "open_count": sum(open_by_sub.values()),
        "open_by_kind": open_by_sub,
        "pending_count": pending,
        "wait_count": wait,
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
        "last_key": jr.last_key if jr else None,
        "last_result": last_result,
        "next_run_at": nxt.isoformat(sep=" ", timespec="minutes") if nxt else None,
    }


def _effective_mode_of(channel: str, code: str, pol: dict, rcfg: dict) -> str:
    if channel == "recon":
        if not rcfg.get("enabled"):
            return "OFF"
        return "DIGEST" if rcfg.get("mode") == "digest" else "REALTIME"
    if channel == "realtime_todos":
        rt = pol["realtime_todos"]
        if not rt.get("enabled") or not rt.get("kinds", {}).get(code, True):
            return "OFF"
        return "NATIVE_TODO" if rt.get("auto_native_todo_popup", False) else "INSTANT_CARD"
    if channel == "instant_notices":
        nt = pol["instant_notices"]
        if not nt.get("enabled") or not nt.get("subtypes", {}).get(code, True):
            return "OFF"
        return "INSTANT_CARD"
    if channel in ("erp_alerts", "ledger_alerts"):
        cc = pol[channel]
        if not cc.get("enabled") or code not in (cc.get("kinds") or []):
            return "OFF"
        return "DIGEST" if cc.get("mode") == "digest" else "REALTIME"
    if channel == "ops_alerts":
        oc = pol["ops_alerts"]
        if not oc.get("enabled") or code not in (oc.get("kinds") or []):
            return "OFF"
        return "FOLDED_CARD"
    return "OFF"


def policy_revision(pol: dict, rcfg: dict) -> str:
    return hashlib.sha256(json.dumps([pol, rcfg], sort_keys=True).encode()).hexdigest()


async def full_status(db: AsyncSession) -> dict:
    """前端「系统管理 → 消息推送」总控台所需的全量配置、实时统计与事件映射总表。"""
    pol = await get_policy(db)
    recon_st = await recon_card.status(db)
    rcfg = recon_st["config"]
    now = clock.now()

    open_counts: dict[tuple[str, str], int] = {}
    pending_by_ch: dict[str, int] = {}
    wait_by_ch: dict[str, int] = {}
    pending_by_sub: dict[tuple[str, str], int] = {}
    wait_by_sub: dict[tuple[str, str], int] = {}
    suppressed = 0

    # 非通知且非待发队列的 OPEN 待办仅依赖 (kind, ref_type, level)，直接在 SQL 分组聚合，避免实例化数万条 ORM 对象
    grouped_rows = (
        await db.execute(
            select(Todo.kind, Todo.ref_type, Todo.level, func.count())
            .where(
                Todo.state == "OPEN",
                Todo.is_notice.is_(False),
                or_(Todo.push_state.is_(None), Todo.push_state.notin_(("PENDING", "WAIT"))),
            )
            .group_by(Todo.kind, Todo.ref_type, Todo.level)
        )
    ).all()
    for kind, ref_type, level, cnt in grouped_rows:
        stub = SimpleNamespace(kind=kind, ref_type=ref_type, level=level, is_notice=False, title="")
        ch, subkey, _ = classify_todo(stub)
        open_counts[(ch, subkey)] = open_counts.get((ch, subkey), 0) + int(cnt or 0)

    detail_todos = (
        await db.scalars(
            select(Todo).where(
                ((Todo.state == "OPEN") & Todo.is_notice.is_(True))
                | Todo.push_state.in_(("PENDING", "WAIT"))
            )
        )
    ).all()
    for t in detail_todos:
        ch, subkey, _ = classify_todo(t)
        if t.state == "OPEN":
            open_counts[(ch, subkey)] = open_counts.get((ch, subkey), 0) + 1
        if t.push_state == "PENDING":
            pending_by_ch[ch] = pending_by_ch.get(ch, 0) + 1
            pending_by_sub[(ch, subkey)] = pending_by_sub.get((ch, subkey), 0) + 1
            if await todo_card_action(db, t, policy=pol, recon_cfg=rcfg, now=now) == "SKIP":
                suppressed += 1
        elif t.push_state == "WAIT":
            wait_by_ch[ch] = wait_by_ch.get(ch, 0) + 1
            wait_by_sub[(ch, subkey)] = wait_by_sub.get((ch, subkey), 0) + 1
            if await todo_card_action(db, t, policy=pol, recon_cfg=rcfg, now=now) == "SKIP":
                suppressed += 1

    def _sub_map(ch: str, codes: tuple[str, ...]) -> dict[str, int]:
        return {c: open_counts.get((ch, c), 0) for c in codes}

    row = await db.get(SysSetting, POLICY_KEY)
    updated_by_name = None
    if row and row.updated_by:
        u = await db.get(User, row.updated_by)
        updated_by_name = u.name if u else None

    catalog: list[dict] = []
    # 1. 实时业务待办
    for item in REALTIME_TODO_META:
        code = item["code"]
        catalog.append({
            "channel": "realtime_todos",
            "channel_name": "实时业务待办",
            "code": code,
            "name": item["name"],
            "desc": item["desc"],
            "recipients": item["recipients"],
            "open_count": open_counts.get(("realtime_todos", code), 0),
            "pending_count": pending_by_sub.get(("realtime_todos", code), 0),
            "wait_count": 0,
            "effective_mode": _effective_mode_of("realtime_todos", code, pol, rcfg),
        })
    # 2. 对账差异
    for code, name, desc, recips in (
        ("claim", "单据对账待核对（RECON_CONFIRM）", "单据对账存在异常待领料对账员核对确认", "实时按经手人和归属人，汇总优先归属人，无人时按领料对账员岗兜底"),
        ("resolve", "单据对账待关账（RECON_CLOSE）", "领料对账员已确认对账，待关账复核员复核关账", "有效关账复核员，无人时由系统管理员接收"),
        ("escalate", "对账超时升级与三级挂账", "对账待办满 48h 二级升级、满 3 天三级挂账", "上级、审核岗或兜底管理员，须有单据查看权限"),
    ):
        enabled_scene = bool(rcfg.get("enabled") and (rcfg.get("scenes") or {}).get(code)
                             and code not in recon_st["blocked_scenes"])
        if code in recon_st["blocked_scenes"]:
            recips = "已暂停，需移除申请人全员默认岗"
        elif code in ("claim", "resolve") and rcfg.get("recipient_mode") == "custom":
            names = {r["code"]: r["name"] for r in recon_st["options"]["roles"]}
            roles = [names.get(k, k) for k in rcfg[code + "_roles"]]
            recips = f"自定义岗位：{'、'.join(roles) or '无'}，有效期内指定 {len(recon_card.personal_ids(rcfg, code + '_user_ids'))} 人，按单据权限过滤"
        catalog.append({
            "channel": "recon",
            "channel_name": "对账差异",
            "code": code,
            "name": name,
            "desc": desc,
            "recipients": recips,
            "open_count": open_counts.get(("recon", code), 0),
            "pending_count": pending_by_sub.get(("recon", code), 0),
            "wait_count": wait_by_sub.get(("recon", code), 0),
            "effective_mode": ("DIGEST" if rcfg.get("mode") == "digest" else "REALTIME") if enabled_scene else "OFF",
        })
    # 3. ERP 单据异常
    for item in ERP_ALERT_META:
        code = item["code"]
        catalog.append({
            "channel": "erp_alerts",
            "channel_name": "ERP 单据异常",
            "code": code,
            "name": item["name"],
            "desc": item["desc"],
            "recipients": item["recipients"],
            "open_count": open_counts.get(("erp_alerts", code), 0),
            "pending_count": pending_by_sub.get(("erp_alerts", code), 0),
            "wait_count": wait_by_sub.get(("erp_alerts", code), 0),
            "effective_mode": _effective_mode_of("erp_alerts", code, pol, rcfg),
        })
    # 4. 台账周期预警
    for item in LEDGER_ALERT_META:
        code = item["code"]
        catalog.append({
            "channel": "ledger_alerts",
            "channel_name": "台账周期预警",
            "code": code,
            "name": item["name"],
            "desc": item["desc"],
            "recipients": item["recipients"],
            "open_count": open_counts.get(("ledger_alerts", code), 0),
            "pending_count": pending_by_sub.get(("ledger_alerts", code), 0),
            "wait_count": wait_by_sub.get(("ledger_alerts", code), 0),
            "effective_mode": _effective_mode_of("ledger_alerts", code, pol, rcfg),
        })
    # 5. 系统运维告警
    for item in OPS_ALERT_META:
        code = item["code"]
        catalog.append({
            "channel": "ops_alerts",
            "channel_name": "系统运维告警",
            "code": code,
            "name": item["name"],
            "desc": item["desc"],
            "recipients": item["recipients"],
            "open_count": open_counts.get(("ops_alerts", code), 0),
            "pending_count": pending_by_sub.get(("ops_alerts", code), 0),
            "wait_count": wait_by_sub.get(("ops_alerts", code), 0),
            "effective_mode": _effective_mode_of("ops_alerts", code, pol, rcfg),
        })
    # 6. 即时业务通知
    for grp_name, meta_list in (("即时通知 · 重要", IMPORTANT_NOTICE_META), ("即时通知 · 低打扰", LOW_NOISE_NOTICE_META)):
        for item in meta_list:
            code = item["code"]
            catalog.append({
                "channel": "instant_notices",
                "channel_name": grp_name,
                "code": code,
                "name": item["name"],
                "desc": item["desc"],
                "recipients": item["recipients"],
                "open_count": open_counts.get(("instant_notices", code), 0),
                "pending_count": pending_by_sub.get(("instant_notices", code), 0),
                "wait_count": 0,
                "effective_mode": _effective_mode_of("instant_notices", code, pol, rcfg),
            })

    channels_rt = {
        "erp_alerts": await _channel_runtime(
            db,
            "erp_alerts",
            pol["erp_alerts"],
            _sub_map("erp_alerts", ERP_ALERT_KINDS),
            pending_by_ch.get("erp_alerts", 0),
            wait_by_ch.get("erp_alerts", 0),
        ),
        "ledger_alerts": await _channel_runtime(
            db,
            "ledger_alerts",
            pol["ledger_alerts"],
            _sub_map("ledger_alerts", LEDGER_ALERT_KINDS),
            pending_by_ch.get("ledger_alerts", 0),
            wait_by_ch.get("ledger_alerts", 0),
        ),
        "ops_alerts": await _channel_runtime(
            db,
            "ops_alerts",
            pol["ops_alerts"],
            _sub_map("ops_alerts", OPS_ALERT_KINDS),
            pending_by_ch.get("ops_alerts", 0),
            wait_by_ch.get("ops_alerts", 0),
        ),
        "realtime_todos": {
            "open_count": sum(_sub_map("realtime_todos", REALTIME_TODO_KINDS).values()),
            "pending_count": pending_by_ch.get("realtime_todos", 0),
        },
        "instant_notices": {
            "pending_count": pending_by_ch.get("instant_notices", 0),
        },
    }

    return {
        "configured": settings.wecom_enabled,
        "public_url_configured": bool(settings.public_url),
        "scheduler": settings.enable_scheduler,
        "updated_at": row.updated_at.isoformat(sep=" ", timespec="seconds") if row and row.updated_at else recon_st["updated_at"],
        "updated_by": updated_by_name or recon_st["updated_by"],
        "recon": recon_st,
        "policy": pol,
        "defaults": {"recon": recon_card.DEFAULT_CONFIG, "policy": DEFAULT_POLICY},
        "revision": policy_revision(pol, rcfg),
        "channels": channels_rt,
        "queue_summary": {
            "total_pending": sum(pending_by_ch.values()),
            "total_wait": sum(wait_by_ch.values()),
            "suppressed_count": suppressed,
            "by_channel": {
                ch: {"pending": pending_by_ch.get(ch, 0), "wait": wait_by_ch.get(ch, 0)}
                for ch in ("recon", "erp_alerts", "ledger_alerts", "ops_alerts", "realtime_todos", "instant_notices")
            },
        },
        "catalog": catalog,
        "options": {
            "intervals": list(recon_card.INTERVALS),
            "weekdays": recon_card.WEEKDAY_OPTIONS,
            "erp_kinds": ERP_ALERT_META,
            "ledger_kinds": LEDGER_ALERT_META,
            "ops_kinds": OPS_ALERT_META,
            "realtime_kinds": REALTIME_TODO_META,
            "important_notices": IMPORTANT_NOTICE_META,
            "low_noise_notices": LOW_NOISE_NOTICE_META,
            "erp_link_presets": ERP_LINK_PRESETS,
            "ledger_link_presets": LEDGER_LINK_PRESETS,
        },
    }


async def save_full_policy(db: AsyncSession, user_id: int, body: dict) -> dict:
    """原子保存六通道策略，再统一清理并统计受影响的队列。"""
    if not isinstance(body, dict):
        raise BizError("配置内容格式不正确")
    if "revision" in body:
        locked = (await db.scalars(select(SysSetting).where(
            SysSetting.key.in_((POLICY_KEY, recon_card.CONFIG_KEY))
        ).order_by(SysSetting.key).with_for_update().execution_options(populate_existing=True))).all()
        keys = {r.key for r in locked}
        current = await get_policy(db) if POLICY_KEY in keys else DEFAULT_POLICY
        current_recon = await recon_card.get_config(db) if recon_card.CONFIG_KEY in keys else recon_card.DEFAULT_CONFIG
        if body["revision"] != policy_revision(current, current_recon):
            raise BizError("其他管理员已更新策略，请放弃本地草稿并重新核对最新配置", 409)
    if isinstance(body.get("recon"), dict):
        await recon_card.save_config(db, user_id, body["recon"], clear_queue=False)
    pol_raw = body.get("policy") if isinstance(body.get("policy"), dict) else body
    await save_policy(db, user_id, pol_raw)
    cleanup = await clear_suppressed_queue(db)
    st = await full_status(db)
    st["cleanup"] = cleanup
    return st

"""对账差异企业微信消息卡推送配置、时段/定时调度与汇总发送。

设计原则：
- 只控制对账差异相关的企业微信消息卡发送（RECON_CLAIM / RECON_RESOLVE / ref_type == "diff" 升级与挂账）；
- 不修改对账计算逻辑、站内待办流转，也不影响其他业务类型的企微推送与原生待办；
- 全部配置保存在现有 sys_setting（key = recon_card_push_config），定时汇总状态同样保存在 sys_setting（key = job:recon_card_digest），
  无需改表结构；默认关闭（enabled=False），避免上线未配好时间前刷屏。
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import clock
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import DocRecon, SysSetting, Todo, User
from ..common import JobState, get_job, users_with_role
from ..hooks import recon_view_filter
from ..policies import ROLES, has_perm
from ..policies.eligibility import eligible_ids
from ..queries import managed_recon_doc_ids
from . import escalation
from .client import WeComClient, is_single_userid, make_client
from .constants import WeComError
from .realtime_delivery import RealtimeBatch
from .digest_delivery import deliver_digest, recipient_signature

log = logging.getLogger("rmlm.wecom.recon_card")

CONFIG_KEY = "recon_card_push_config"
DIGEST_JOB = "recon_card_digest"

# 与 services/recon.py CHECK_STATUS_NAMES 异常类型保持一致（不反向导入 services.recon，满足架构分层约束）
DIFF_KIND_LABELS: dict[str, str] = {
    "ERP_INVALID": "金蝶未审/已作废",
    "MAT_MISMATCH": "物料编码不符",
    "OVER_RETURN": "退库超量",
    "SRC_MISMATCH": "源单不符",
    "UNBOUND": "出库未绑定",
    "RETURN_NO_DOC": "退库未核销单据",
    "UNALLOCATED": "退库单待核销",
    "QTY_MISMATCH": "数量未平",
}
DIFF_KINDS: tuple[str, ...] = tuple(DIFF_KIND_LABELS.keys())

INTERVALS: tuple[int, ...] = (15, 30, 60, 120, 240, 480, 720, 1440)
# 调度器每 15 分钟巡检一次：间隔模式留 2 分钟抖动余量；固定时间点模式留 60 分钟窗口避免错过当次巡检，
# 同时防止下午刚启用早上时间点时立刻误补发
INTERVAL_SLACK = timedelta(minutes=2)
DAILY_SLOT_GRACE = timedelta(minutes=60)

WEEKDAYS: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7)
WEEKDAY_OPTIONS = [
    {"value": 1, "label": "周一"},
    {"value": 2, "label": "周二"},
    {"value": 3, "label": "周三"},
    {"value": 4, "label": "周四"},
    {"value": 5, "label": "周五"},
    {"value": 6, "label": "周六"},
    {"value": 7, "label": "周日"},
]

LINK_PRESETS = [
    {"value": "/recon", "label": "对账关账页（/recon）"},
    {"value": "/recon?tab=docs", "label": "对账页签（/recon?tab=docs）"},
    {"value": "/m/todos", "label": "手机端我的待办（/m/todos）"},
]

SCENE_LABELS = {
    "claim": "待确认对账",
    "resolve": "待关账复核",
    "escalate": "超时升级 / 三级挂账",
}

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

DEFAULT_CONFIG: dict = {
    "enabled": False,
    "mode": "digest",  # digest 定时汇总 / realtime 实时逐条
    "weekdays": [1, 2, 3, 4, 5],
    "window_enabled": True,
    "window_start": "09:00",
    "window_end": "18:00",
    "outside_window_policy": "defer",  # defer 顺延至下个允许时段 / skip 跳过不发
    "schedule_type": "daily_times",  # daily_times 每天固定时间点 / interval 固定间隔
    "daily_times": ["09:00"],
    "interval_minutes": 60,
    "skip_when_empty": True,
    "only_on_change": False,
    "scenes": {
        "claim": True,
        "resolve": True,
        "escalate": True,
    },
    "diff_kinds": list(DIFF_KINDS),
    "recipient_mode": "default",  # default 按系统默认岗位 / custom 自定义岗位与人员
    "claim_roles": ["KEEPER"],
    "claim_user_ids": [],
    "resolve_roles": ["FINANCE", "ADMIN"],
    "resolve_user_ids": [],
    "extra_user_ids": [],
    "personal_until": "",
    "personal_reason": "",
    "title_prefix": "【对账提醒】",
    "btn_text": "查看",
    "link_path": "/recon",
    "digest_max_items": 5,
    "realtime_max_per_run": 20,
}


# ------------------------------------------------------------------ 辅助判定
def is_recon_diff_todo(t: Todo) -> bool:
    """是否为单据对账相关待办/通知（不涉及月末关账提醒 CLOSE_REMIND 或其他业务待办）。"""
    return t.ref_type in ("docrecon", "diff") or t.kind in ("RECON_CONFIRM", "RECON_CLOSE", "RECON_CLAIM", "RECON_RESOLVE")


def todo_scene(t: Todo) -> str:
    if t.is_notice or (t.level or 1) >= 2:
        return "escalate"
    if t.kind in ("RECON_CLOSE", "RECON_RESOLVE"):
        return "resolve"
    return "claim"


def _parse_hhmm(raw: str) -> time:
    m = _HHMM_RE.fullmatch((raw or "").strip())
    if not m:
        raise BizError(f"时间格式不正确：{raw}，应为 HH:MM（如 09:00）")
    return time(int(m.group(1)), int(m.group(2)))


def _norm_int_list(raw, *, field_label: str, min_val: int = 1, max_val: int | None = None, strict: bool = False) -> list[int]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple, set)):
        if strict:
            raise BizError(f"{field_label}格式不正确")
        return []
    out: list[int] = []
    for item in raw:
        try:
            v = int(item)
        except (TypeError, ValueError):
            if strict:
                raise BizError(f"{field_label}包含无效值：{item}") from None
            continue
        if v < min_val or (max_val is not None and v > max_val):
            if strict:
                raise BizError(f"{field_label}包含超出范围的值：{v}")
            continue
        if v not in out:
            out.append(v)
    return out


def _norm_str_list(raw, *, allowed: set[str] | tuple[str, ...], field_label: str, strict: bool = False) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple, set)):
        if strict:
            raise BizError(f"{field_label}格式不正确")
        return []
    allowed_set = set(allowed)
    out: list[str] = []
    for item in raw:
        val = str(item or "").strip()
        if not val:
            continue
        if val not in allowed_set:
            if strict:
                raise BizError(f"{field_label}包含不支持的选项：{val}")
            continue
        if val not in out:
            out.append(val)
    return out


_LEGACY_DIFF_KIND_MAP: dict[str, str] = {
    "LL_UNBOUND": "UNBOUND",
    "LL_MISMATCH": "QTY_MISMATCH",
    "TL_MISMATCH": "UNALLOCATED",
    "BF_MISMATCH": "UNALLOCATED",
    "EVT_NO_ERP": "RETURN_NO_DOC",
    "ERP_UNPOSTED": "ERP_INVALID",
}
_LEGACY_ROLE_MAP: dict[str, str] = {
    "RECON": "KEEPER",
    "WAREHOUSE": "KEEPER",
    "MANAGER": "APPROVER",
    "DEPT_HEAD": "APPROVER",
    "VP": "APPROVER",
}


def _blocked_scenes(cfg: dict) -> set[str]:
    """保留存量配置以便管理员修正，禁止危险环节的岗位、指定人员及抄送整体下发。"""
    if cfg.get("recipient_mode") != "custom":
        return set()
    return {scene for scene in ("claim", "resolve") if "USER" in (cfg.get(f"{scene}_roles") or [])}


def _recipient_warnings(cfg: dict) -> list[str]:
    return [
        f"「{SCENE_LABELS[scene]}」已暂停推送。申请人是全员默认岗位，请移除后重新选择接收人。"
        for scene in sorted(_blocked_scenes(cfg))
    ]


def personal_settings(raw: dict, strict: bool) -> dict:
    """按通道保存人员例外。旧策略没有期限时仍逐条复核当前可见范围。"""
    until = str(raw.get("personal_until") or "").strip()
    reason = str(raw.get("personal_reason") or "").strip()
    if until:
        try:
            until = date.fromisoformat(until).isoformat()
        except ValueError:
            if strict:
                raise BizError("人员例外截止日期格式不正确") from None
            until = date.min.isoformat()
    if strict and len(reason) > 120:
        raise BizError("人员例外说明最多 120 字")
    return {"personal_until": until, "personal_reason": reason[:120]}


def personal_ids(cfg: dict, field: str = "extra_user_ids") -> list[int]:
    until = cfg.get("personal_until")
    if until and until < clock.today().isoformat():
        return []
    return list(cfg.get(field) or [])


def normalize_config(raw: dict | None, *, strict: bool = False) -> dict:
    """将输入配置合并默认值并规范化；strict=True 时对非法项抛出中文 BizError。"""
    src = raw if isinstance(raw, dict) else {}
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(personal_settings(src, strict))

    if "enabled" in src:
        cfg["enabled"] = bool(src["enabled"])

    if "mode" in src:
        mode = str(src["mode"] or "").strip()
        if mode in ("digest", "realtime"):
            cfg["mode"] = mode
        elif strict:
            raise BizError("推送模式只能选择定时汇总（digest）或实时逐条（realtime）")

    if "weekdays" in src:
        wds = sorted(_norm_int_list(src["weekdays"], field_label="生效星期", min_val=1, max_val=7, strict=strict))
        cfg["weekdays"] = wds

    if "window_enabled" in src:
        cfg["window_enabled"] = bool(src["window_enabled"])

    for field, label in (("window_start", "允许开始时间"), ("window_end", "允许结束时间")):
        if field in src and src[field] is not None:
            val = str(src[field]).strip()
            if _HHMM_RE.fullmatch(val):
                cfg[field] = val
            elif strict:
                raise BizError(f"{label}格式不正确：{val}，应为 HH:MM（如 09:00）")

    if "outside_window_policy" in src:
        pol = str(src["outside_window_policy"] or "").strip()
        if pol in ("defer", "skip"):
            cfg["outside_window_policy"] = pol
        elif strict:
            raise BizError("非允许时段策略只能选顺延发送（defer）或跳过不发（skip）")

    if "schedule_type" in src:
        st = str(src["schedule_type"] or "").strip()
        if st in ("daily_times", "interval"):
            cfg["schedule_type"] = st
        elif strict:
            raise BizError("定时调度方式只能选每天固定时间点（daily_times）或固定间隔（interval）")

    if "daily_times" in src:
        dts = src["daily_times"]
        if isinstance(dts, str):
            dts = [p.strip() for p in dts.split(",") if p.strip()]
        if not isinstance(dts, (list, tuple)):
            if strict:
                raise BizError("每日发送时间点格式不正确")
            dts = []
        clean_times: list[str] = []
        for t_str in dts:
            s = str(t_str or "").strip()
            if not s:
                continue
            if not _HHMM_RE.fullmatch(s):
                if strict:
                    raise BizError(f"发送时间点格式不正确：{s}，应为 HH:MM（如 09:00）")
                continue
            if s not in clean_times:
                clean_times.append(s)
        clean_times.sort()
        if strict and len(clean_times) > 12:
            raise BizError("每日发送时间点最多设置 12 个")
        cfg["daily_times"] = clean_times[:12]

    if "interval_minutes" in src:
        try:
            iv = int(src["interval_minutes"])
        except (TypeError, ValueError):
            if strict:
                raise BizError("推送间隔格式不正确") from None
            iv = DEFAULT_CONFIG["interval_minutes"]
        if iv in INTERVALS:
            cfg["interval_minutes"] = iv
        elif strict:
            raise BizError(f"推送间隔只能选 {'、'.join(str(i) for i in INTERVALS)} 分钟")

    if "skip_when_empty" in src:
        cfg["skip_when_empty"] = bool(src["skip_when_empty"])
    if "only_on_change" in src:
        cfg["only_on_change"] = bool(src["only_on_change"])

    if "scenes" in src:
        sc = src["scenes"]
        if isinstance(sc, dict):
            for k in ("claim", "resolve", "escalate"):
                if k in sc:
                    cfg["scenes"][k] = bool(sc[k])
        elif strict:
            raise BizError("触发环节配置格式不正确")

    if "diff_kinds" in src:
        raw_kinds = src["diff_kinds"]
        if isinstance(raw_kinds, (list, tuple, set)):
            raw_kinds = [_LEGACY_DIFF_KIND_MAP.get(str(x or "").strip(), x) for x in raw_kinds]
        cfg["diff_kinds"] = _norm_str_list(raw_kinds, allowed=DIFF_KINDS, field_label="差异类型", strict=strict)

    if "recipient_mode" in src:
        rm = str(src["recipient_mode"] or "").strip()
        if rm in ("default", "custom"):
            cfg["recipient_mode"] = rm
        elif strict:
            raise BizError("接收人模式只能选系统默认（default）或自定义（custom）")

    for field, label in (("claim_roles", "待认领接收岗位"), ("resolve_roles", "待关闭接收岗位")):
        if field in src:
            raw_roles = src[field]
            if isinstance(raw_roles, (list, tuple, set)):
                raw_roles = [_LEGACY_ROLE_MAP.get(str(x or "").strip(), x) for x in raw_roles]
            cfg[field] = _norm_str_list(raw_roles, allowed=set(ROLES), field_label=label, strict=strict)

    for field, label in (
        ("claim_user_ids", "待认领指定人员"),
        ("resolve_user_ids", "待关闭指定人员"),
        ("extra_user_ids", "额外抄送人员"),
    ):
        if field in src:
            cfg[field] = _norm_int_list(src[field], field_label=label, min_val=1, strict=strict)

    if "title_prefix" in src and src["title_prefix"] is not None:
        prefix = str(src["title_prefix"]).strip()
        if strict and len(prefix) > 20:
            raise BizError("卡片标题前缀不能超过 20 个字")
        cfg["title_prefix"] = prefix[:20]

    if "btn_text" in src and src["btn_text"] is not None:
        btn = str(src["btn_text"]).strip()
        if strict and (not btn or len(btn) > 8):
            raise BizError("卡片按钮文案须为 1~8 个字")
        cfg["btn_text"] = (btn or "查看")[:8]

    if "link_path" in src and src["link_path"] is not None:
        lp = str(src["link_path"]).strip()
        if strict:
            if not lp or not lp.startswith("/") or lp.startswith("//") or len(lp) > 120:
                raise BizError("跳转路径必须以单个 / 开头（站内路径），且不超过 120 个字符")
        if lp.startswith("/") and not lp.startswith("//"):
            cfg["link_path"] = lp[:120]

    for field, label, lo, hi in (
        ("digest_max_items", "汇总展示条数上限", 1, 20),
        ("realtime_max_per_run", "实时单批推送上限", 1, 100),
    ):
        if field in src and src[field] is not None:
            try:
                val = int(src[field])
            except (TypeError, ValueError):
                if strict:
                    raise BizError(f"{label}必须为整数") from None
                val = DEFAULT_CONFIG[field]
            if val < lo or val > hi:
                if strict:
                    raise BizError(f"{label}须在 {lo}~{hi} 之间")
                val = max(lo, min(hi, val))
            cfg[field] = val

    # 严格业务组合校验
    if strict:
        if _blocked_scenes(cfg):
            raise BizError("申请人是全员默认岗位，不能作为对账推送的接收岗位，请移除后重新选择")
        if not cfg["weekdays"]:
            raise BizError("请至少勾选 1 个生效星期")
        if cfg["schedule_type"] == "daily_times" and not cfg["daily_times"]:
            raise BizError("定时汇总选择「每天固定时间点」时，请至少设置 1 个发送时间点")
        if cfg["enabled"]:
            if not any(cfg["scenes"].values()):
                raise BizError("开启推送时，请至少选择 1 个触发环节（待认领 / 待关闭 / 升级挂账）")
            if not cfg["diff_kinds"]:
                raise BizError("开启推送时，请至少选择 1 种差异类型")
            if cfg["recipient_mode"] == "custom":
                if cfg["scenes"]["claim"] and not (cfg["claim_roles"] or cfg["claim_user_ids"] or cfg["extra_user_ids"]):
                    raise BizError("自定义接收人模式下，已启用「待认领差异」，请配置待认领接收岗位、指定人员或额外抄送人")
                if cfg["scenes"]["resolve"] and not (cfg["resolve_roles"] or cfg["resolve_user_ids"] or cfg["extra_user_ids"]):
                    raise BizError("自定义接收人模式下，已启用「待关闭差异」，请配置待关闭接收岗位、指定人员或额外抄送人")

    return cfg


async def get_config(db: AsyncSession) -> dict:
    """读取网页保存的对账差异消息卡配置；未配置时返回默认（关闭）。"""
    row = await db.get(SysSetting, CONFIG_KEY)
    if row is None or not (row.value or "").strip():
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        loaded = json.loads(row.value)
    except ValueError:
        return copy.deepcopy(DEFAULT_CONFIG)
    return normalize_config(loaded, strict=False)


async def save_config(db: AsyncSession, user_id: int, raw: dict, *, clear_queue: bool = True) -> dict:
    """校验并保存网页配置到 sys_setting；切换为关闭或定时模式时清理遗留的顺延实时待办标记。"""
    cfg = normalize_config(raw, strict=True)
    # 校验自定义人员 ID 确实存在
    all_uids = sorted(set(cfg["claim_user_ids"]) | set(cfg["resolve_user_ids"]) | set(cfg["extra_user_ids"]))
    if all_uids:
        existing_ids = set((await db.scalars(select(User.id).where(User.id.in_(all_uids)))).all())
        missing = [i for i in all_uids if i not in existing_ids]
        if missing:
            raise BizError(f"指定的接收人不存在（ID：{', '.join(str(i) for i in missing)}）")

    payload = json.dumps(cfg, ensure_ascii=False)
    row = await db.get(SysSetting, CONFIG_KEY)
    if row is None:
        db.add(SysSetting(key=CONFIG_KEY, value=payload, updated_by=user_id))
    else:
        row.value = payload
        row.updated_by = user_id
        row.updated_at = clock.now()

    # 若已关闭或切换到定时汇总模式，清掉旧的 PENDING / WAIT 队列，避免切回实时模式或下次补发时发出陈年旧卡
    if clear_queue and (not cfg["enabled"] or cfg["mode"] != "realtime"):
        for t in (await db.scalars(select(Todo).where(Todo.push_state.in_(("PENDING", "WAIT"))))).all():
            if is_recon_diff_todo(t):
                t.push_state = None
    await db.flush()
    return cfg


# ------------------------------------------------------------------ 时间窗口与定时计划
def is_in_window(cfg: dict, dt: datetime | None = None) -> bool:
    """判断给定时刻是否落在生效星期与允许发送时段内。"""
    dt = dt or clock.now()
    weekdays = cfg.get("weekdays") or []
    if dt.isoweekday() not in weekdays:
        return False
    if not cfg.get("window_enabled", True):
        return True
    start = _parse_hhmm(cfg.get("window_start") or "09:00")
    end = _parse_hhmm(cfg.get("window_end") or "18:00")
    cur = time(dt.hour, dt.minute)
    if start == end:
        return True
    if start < end:
        return start <= cur <= end
    # 支持跨夜时段（例如 22:00 ~ 06:00）
    return cur >= start or cur <= end


def due_digest_slot(cfg: dict, jr: JobState | None, now: datetime | None = None) -> str | None:
    """定时汇总是否到点：到点返回本次槽位标识（写入 job:recon_card_digest.last_key），否则返回 None。"""
    now = now or clock.now()
    if not cfg.get("enabled") or cfg.get("mode") != "digest":
        return None
    weekdays = set(cfg.get("weekdays") or [])
    if not weekdays:
        return None

    stype = cfg.get("schedule_type") or "daily_times"
    last_key = jr.last_key if jr else None

    if stype == "daily_times":
        times = cfg.get("daily_times") or []
        if not times:
            return None
        # 检查昨天与今天（覆盖 23:45 → 次日 00:05 跨零点巡检），取最近一个落入 [slot, slot + 60m) 的槽位
        candidates: list[tuple[datetime, str]] = []
        for delta_days in (-1, 0):
            d = now.date() + timedelta(days=delta_days)
            if d.isoweekday() not in weekdays:
                continue
            for t_str in times:
                slot_dt = datetime.combine(d, _parse_hhmm(t_str))
                if slot_dt <= now < slot_dt + DAILY_SLOT_GRACE:
                    candidates.append((slot_dt, f"{d.isoformat()} {t_str}"))
        if not candidates:
            return None
        candidates.sort(key=lambda x: x[0])
        _, slot_key = candidates[-1]
        if last_key and not last_key.startswith("iv:") and last_key >= slot_key:
            return None
        return slot_key

    # interval 模式：结合生效星期 + 可选允许时段 + 距上次推送满间隔
    if not is_in_window(cfg, now):
        return None
    iv = int(cfg.get("interval_minutes") or 60)
    if jr is None or jr.last_run_at is None:
        return f"iv:{now.strftime('%Y-%m-%d %H:%M')}"
    if now - jr.last_run_at >= timedelta(minutes=iv) - INTERVAL_SLACK:
        return f"iv:{now.strftime('%Y-%m-%d %H:%M')}"
    return None


def next_digest_run(cfg: dict, jr: JobState | None, now: datetime | None = None) -> datetime | None:
    """推算下一次定时汇总推送时间，供前端状态条展示。"""
    now = now or clock.now()
    if not cfg.get("enabled") or cfg.get("mode") != "digest":
        return None
    weekdays = set(cfg.get("weekdays") or [])
    if not weekdays:
        return None

    stype = cfg.get("schedule_type") or "daily_times"
    last_key = jr.last_key if jr else None

    if stype == "daily_times":
        times = cfg.get("daily_times") or []
        if not times:
            return None
        for offset in range(0, 8):
            d = now.date() + timedelta(days=offset)
            if d.isoweekday() not in weekdays:
                continue
            for t_str in times:
                slot_dt = datetime.combine(d, _parse_hhmm(t_str))
                slot_key = f"{d.isoformat()} {t_str}"
                if last_key and not last_key.startswith("iv:") and last_key >= slot_key:
                    continue
                if slot_dt >= now or (slot_dt <= now < slot_dt + DAILY_SLOT_GRACE):
                    return max(slot_dt, now) if slot_dt < now else slot_dt
        return None

    # interval 模式
    iv = int(cfg.get("interval_minutes") or 60)
    base = now if (jr is None or jr.last_run_at is None) else max(now, jr.last_run_at + timedelta(minutes=iv))
    if is_in_window(cfg, base):
        return base
    # 找不到当前窗口时，向前搜索最近一个满足星期和允许时段开始时刻的时间点
    start_t = _parse_hhmm(cfg.get("window_start") or "09:00") if cfg.get("window_enabled", True) else time(0, 0)
    for offset in range(0, 8):
        d = base.date() + timedelta(days=offset)
        if d.isoweekday() not in weekdays:
            continue
        cand = datetime.combine(d, start_t)
        if cand >= base and is_in_window(cfg, cand):
            return cand
    return None


# ------------------------------------------------------------------ 实时模式判定与发送
def _matches_record(cfg: dict, t: Todo, rec: DocRecon | None) -> bool:
    scene = todo_scene(t)
    if not (cfg.get("scenes") or {}).get(scene, False) or scene in _blocked_scenes(cfg):
        return False
    if t.ref_type not in ("docrecon", "diff") or rec is None:
        return False
    allowed_kinds = set(cfg.get("diff_kinds") or [])
    return bool(allowed_kinds and (rec.issue_count == 0 or rec.check_status in allowed_kinds))


async def todo_matches_config(db: AsyncSession, cfg: dict, t: Todo) -> bool:
    """检查单条待办是否仍在管、命中推送环节与差异类型。"""
    rec = await db.scalar(select(DocRecon).where(
        DocRecon.id == t.ref_id, DocRecon.erp_doc_id.in_(managed_recon_doc_ids())
    ))
    return _matches_record(cfg, t, rec)


async def _resolve_users_by_roles_and_ids(db: AsyncSession, roles: list[str], user_ids: list[int]) -> list[User]:
    by_id: dict[int, User] = {}
    for r in roles:
        if r == "USER":
            continue
        for u in await users_with_role(db, r):
            by_id[u.id] = u
    if user_ids:
        ids = set(user_ids) & await eligible_ids(db)
        for u in (await db.scalars(select(User).where(User.id.in_(ids), User.active.is_(True)))).all():
            by_id[u.id] = u
    return [by_id[k] for k in sorted(by_id)]


async def _realtime_candidates(db: AsyncSession, cfg: dict, todos: list[Todo]) -> Callable[[list[Todo]], list[User]]:
    """按批加载岗位、责任人与抄送人。入队只看基础资格，实发再逐单复核经手范围。"""
    blocked = _blocked_scenes(cfg)
    extra = set(personal_ids(cfg))
    fixed: dict[str, list[User]] = {}
    if cfg.get("recipient_mode") == "custom":
        for scene in ({todo_scene(t) for t in todos} & {"claim", "resolve"}) - blocked:
            fixed[scene] = await _resolve_users_by_roles_and_ids(
                db, cfg.get(f"{scene}_roles") or [], list(extra | set(personal_ids(cfg, f"{scene}_user_ids"))),
            )
    direct = {t.user_id for t in todos if todo_scene(t) not in fixed and todo_scene(t) not in blocked}
    users = await _resolve_users_by_roles_and_ids(db, [], list(direct | extra)) if direct else []
    by_id = {u.id: u for u in users}

    def candidates(group: list[Todo]) -> list[User]:
        scene = todo_scene(group[0])
        if scene in blocked:
            return []
        targets = fixed.get(scene)
        if targets is None:
            ids = extra | {t.user_id for t in group}
            targets = [by_id[i] for i in sorted(ids) if i in by_id]
        return list({
            u.wecom_userid: u for u in targets if u.active and is_single_userid(u.wecom_userid) and has_perm(u, "recon:view")
        }.values())

    return candidates


async def has_realtime_recipient(db: AsyncSession, cfg: dict, t: Todo) -> bool:
    candidates = await _realtime_candidates(db, cfg, [t])
    return bool(candidates([t]))


async def realtime_action(db: AsyncSession, t: Todo, cfg: dict | None = None, now: datetime | None = None) -> str:
    """判定新产生的对账差异待办在实时模式下的动作：SEND / WAIT / SKIP。"""
    cfg = cfg if cfg is not None else await get_config(db)
    if not cfg.get("enabled") or cfg.get("mode") != "realtime":
        return "SKIP"
    if not await todo_matches_config(db, cfg, t):
        return "SKIP"
    if not await has_realtime_recipient(db, cfg, t):
        return "SKIP"
    if is_in_window(cfg, now):
        return "SEND"
    return "WAIT" if cfg.get("outside_window_policy") == "defer" else "SKIP"


def _card_url(link_path: str) -> str:
    base = settings.public_url
    path = (link_path or "/recon").strip()
    if not path.startswith("/"):
        path = "/" + path
    return base + path


def _prefixed_title(prefix: str, title: str) -> str:
    p = (prefix or "").strip()
    t = (title or "").strip()
    if not p or t.startswith(p):
        return t[:60]
    return f"{p}{t}"[:60]


async def _send_card(client: WeComClient, userids: list[str], title: str, desc: str, url: str, btntxt: str = "查看") -> dict:
    btn = (btntxt or "查看").strip()[:12] or "查看"
    if btn == "查看":
        return await client.send_card(userids, title, desc, url)
    try:
        return await client.send_card(userids, title, desc, url, btntxt=btn)
    except TypeError:
        return await client.send_card(userids, title, desc, url)


# 供同包 policy.py 复用的公开别名
HHMM_RE = _HHMM_RE
parse_hhmm = _parse_hhmm
norm_int_list = _norm_int_list
norm_str_list = _norm_str_list
card_url = _card_url
prefixed_title = _prefixed_title
send_card_message = _send_card


async def _realtime_card_of(db: AsyncSession, cfg: dict, t: Todo) -> tuple[str, str]:
    scene = todo_scene(t)
    head = "通知" if t.is_notice else SCENE_LABELS.get(scene, "对账差异")
    lines = [f"{head} · {t.created_at:%m-%d %H:%M}"]
    if t.ref_type in ("docrecon", "diff") and t.ref_id:
        rec = await db.get(DocRecon, t.ref_id)
        if rec is not None:
            st_name = DIFF_KIND_LABELS.get(rec.check_status, rec.check_status)
            lines.append(f"{rec.erp_doc_no}（{st_name} · 异常 {rec.issue_count} 项）")
    if t.due_at:
        lines.append(f"请在 {t.due_at:%m-%d %H:%M} 前处理")
    if (t.level or 1) >= 2:
        lines.append("已升级")
    if not t.is_notice:
        lines.append("已同步企微待办，点击直接进入系统处理" if t.wecom_todo_id else "点击直接进入系统处理")
    return _prefixed_title(cfg.get("title_prefix") or "", t.title), "\n".join(lines)[:250]


async def send_realtime_todos(
    db: AsyncSession,
    todos: list[Todo],
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """发送一批对账差异实时消息卡（支持时段顺延、环节/类型筛选、自定义接收人、防刷屏折叠）。"""
    stats = {"sent": 0, "failed": 0}
    if not todos:
        return stats
    cfg = await get_config(db)
    now = clock.now()

    if not cfg.get("enabled") or cfg.get("mode") != "realtime":
        for t in todos:
            t.push_state = None
        await db.flush()
        return stats

    records = {
        r.id: r for r in (await db.scalars(select(DocRecon).where(
            DocRecon.id.in_({t.ref_id for t in todos if t.ref_id}),
            DocRecon.erp_doc_id.in_(managed_recon_doc_ids()),
        ))).all()
    }
    eligible: list[Todo] = []
    for t in todos:
        if t.state != "OPEN" and (not t.is_notice or t.level == 2 or t.title.startswith("【三级挂账】")):
            t.push_state = None
            continue
        if not _matches_record(cfg, t, records.get(t.ref_id)):
            t.push_state = None
            continue
        eligible.append(t)

    if not eligible:
        await db.flush()
        return stats

    if not is_in_window(cfg, now):
        pol = cfg.get("outside_window_policy") or "defer"
        for t in eligible:
            t.push_state = "WAIT" if pol == "defer" else None
        await db.flush()
        return stats

    # 按同一业务差异事项聚合，避免自定义接收人/抄送人收到重复卡片
    extra_ids = set(personal_ids(cfg))
    parents = await escalation.sources(db, eligible)
    groups: dict[tuple, list[Todo]] = {}
    for t in eligible:
        by_person = not extra_ids and (cfg.get("recipient_mode") == "default" or escalation.is_upgrade(t))
        key = escalation.group_key(t, parents, by_person=by_person)
        groups.setdefault(key, []).append(t)

    # 构建每个企微接收人的待发事项队列
    can_view = await recon_view_filter(db, [records[rid] for rid in {t.ref_id for t in eligible}])
    candidates = await _realtime_candidates(db, cfg, eligible)
    receipts = RealtimeBatch()
    await receipts.load(db, eligible)
    by_wx: dict[str, list[tuple[Todo, list[Todo]]]] = {}
    for group in groups.values():
        rep = group[0]
        recips = [u for u in candidates(group) if can_view(u, rep.ref_id)]
        # 同组内有上级可见时，其他上级及所有抄送人都不可见的记录仍要退出队列。
        unclaimed = {t.id for t in group}
        for u in recips:
            affected = escalation.for_recipient(group, u.id, extra_ids)
            unclaimed.difference_update(t.id for t in affected)
            affected = receipts.pending(u.wecom_userid, affected)
            if affected:
                by_wx.setdefault(u.wecom_userid, []).append((affected[0], affected))
        for t in group:
            if t.id in unclaimed:
                t.push_state = None

    if not by_wx:
        await receipts.finish(db)
        return stats

    url = _card_url(cfg.get("link_path") or "/recon")
    btn = cfg.get("btn_text") or "查看"
    cap = max(1, int(cfg.get("realtime_max_per_run") or 20))
    prefix = cfg.get("title_prefix") or ""

    own = client is None
    client = client or client_factory()
    try:
        for wx_uid, items in by_wx.items():
            # 超过单批每人上限时：前 cap-1 条逐条发送，其余折叠成 1 条汇总卡片防刷屏
            if len(items) > cap:
                singles = items[: cap - 1]
                folded = items[cap - 1 :]
            else:
                singles = items
                folded = []

            for rep, affected in singles:
                title, desc = await _realtime_card_of(db, cfg, rep)
                title, desc = escalation.merged_card(affected, parents, title, desc, prefix)
                try:
                    await _send_card(client, [wx_uid], title, desc, url, btntxt=btn)
                    receipts.success(wx_uid, affected)
                    stats["sent"] += 1
                except WeComError as e:
                    stats["failed"] += 1
                    receipts.failure(affected)
                    log.warning("push recon todo %s to %s failed: %s", rep.id, wx_uid, e)

            if folded:
                folded_todos = [t for _, aff in folded for t in aff]
                fold_title = _prefixed_title(prefix, f"另有 {len(folded)} 条对账差异待处理")
                preview_lines = [f"对账差异提醒 · {now:%m-%d %H:%M}"]
                for idx, (_, affected) in enumerate(folded[:3], start=1):
                    preview_lines.append(f"{idx}. {escalation.folded_line(affected, parents)}")
                if len(folded) > 3:
                    preview_lines.append(f"……共 {len(folded)} 条，点击进入系统查看全部")
                else:
                    preview_lines.append("点击进入系统查看全部")
                try:
                    await _send_card(client, [wx_uid], fold_title, "\n".join(preview_lines)[:250], url, btntxt=btn)
                    receipts.success(wx_uid, folded_todos)
                    stats["sent"] += 1
                except WeComError as e:
                    stats["failed"] += 1
                    receipts.failure(folded_todos)
                    log.warning("push folded recon todos to %s failed: %s", wx_uid, e)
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
    """每 15 分钟巡检：发送非时段内顺延暂存（push_state=WAIT）的对账差异消息卡。"""
    cfg = await get_config(db)

    async def has_copies(t: Todo) -> bool:
        return is_recon_diff_todo(t) and bool(cfg.get("extra_user_ids"))

    rows = [t for t in await escalation.read_batch(db, "WAIT", has_copies=has_copies) if is_recon_diff_todo(t)]
    if not rows:
        return {"sent": 0, "failed": 0, "deferred": 0}
    if not cfg.get("enabled") or cfg.get("mode") != "realtime":
        for t in rows:
            t.push_state = None
        await db.flush()
        return {"sent": 0, "failed": 0, "cleared": len(rows)}
    if not is_in_window(cfg):
        return {"sent": 0, "failed": 0, "deferred": len(rows)}
    return await send_realtime_todos(db, rows, client=client, client_factory=client_factory)


# ------------------------------------------------------------------ 定时汇总模式
def _fmt_qty(v) -> str:
    t = format(v.normalize(), "f")
    return "0" if t in ("-0", "") else t


def _recon_brief(rec: DocRecon) -> str:
    kname = DIFF_KIND_LABELS.get(rec.check_status, rec.check_status)
    return f"[{kname}] {rec.erp_doc_no}（异常 {rec.issue_count} 项）" if rec.issue_count > 0 else f"[待关账] {rec.erp_doc_no}"


async def _job(db: AsyncSession) -> JobState:
    return await get_job(db, DIGEST_JOB) or JobState(name=DIGEST_JOB)


async def build_digest_payload(db: AsyncSession, cfg: dict) -> dict:
    """按配置聚合当前待确认对账/待关账单据与升级待办，生成按人合并的汇总消息卡列表（纯只读）。"""
    blocked = _blocked_scenes(cfg)
    scenes = {k: enabled and k not in blocked for k, enabled in (cfg.get("scenes") or {}).items()}
    allowed_kinds = set(cfg.get("diff_kinds") or [])
    now = clock.now()

    open_recons = list(
        (
            await db.scalars(
                select(DocRecon)
                .where(DocRecon.state != "CLOSED", DocRecon.erp_doc_id.in_(managed_recon_doc_ids()))
                .order_by(DocRecon.id.desc())
            )
        ).all()
    )
    claim_recons = [
        r for r in open_recons
        if r.state == "PENDING" and r.issue_count > 0 and r.check_status in allowed_kinds
    ] if scenes.get("claim") else []
    resolve_recons = [
        r for r in open_recons
        if r.state == "CONFIRMED"
    ] if scenes.get("resolve") else []

    rec_by_id = {r.id: r for r in open_recons}
    escalate_todos: list[Todo] = []
    if scenes.get("escalate") and rec_by_id:
        for t in (
            await db.scalars(
                select(Todo)
                .where(Todo.ref_type.in_(("docrecon", "diff")), Todo.state == "OPEN", Todo.ref_id.in_(rec_by_id))
                .order_by(Todo.id.desc())
            )
        ).all():
            if not (t.is_notice or (t.level or 1) >= 2):
                continue
            r = rec_by_id.get(t.ref_id) if t.ref_id else None
            if r is not None and r.issue_count > 0 and r.check_status not in allowed_kinds:
                continue
            escalate_todos.append(t)

    matched_recons = claim_recons + resolve_recons
    sig_obj = {
        "recons": sorted((r.id, r.state, r.check_status, r.issue_count, r.owner_id or 0) for r in matched_recons),
        "escalates": sorted((t.id, t.user_id, t.level, t.is_notice) for t in escalate_todos),
    }
    signature = hashlib.sha1(json.dumps(sig_obj, separators=(",", ":")).encode()).hexdigest()[:16]

    review_ids = {r.id for r in matched_recons} | {t.ref_id for t in escalate_todos}
    can_view = await recon_view_filter(db, [rec_by_id[rid] for rid in review_ids])
    excluded_ids: set[int] = set()
    direct_ids = {t.user_id for t in escalate_todos}
    if cfg.get("recipient_mode") == "default":
        direct_ids.update(r.owner_id for r in claim_recons if r.owner_id)
    direct = {u.id: u for u in await _resolve_users_by_roles_and_ids(db, [], list(direct_ids))}
    extra_users = await _resolve_users_by_roles_and_ids(db, [], personal_ids(cfg))
    if cfg.get("recipient_mode") == "custom":
        claim_pool = await _resolve_users_by_roles_and_ids(db, cfg.get("claim_roles") or [], personal_ids(cfg, "claim_user_ids"))
        resolve_pool = await _resolve_users_by_roles_and_ids(db, cfg.get("resolve_roles") or [], personal_ids(cfg, "resolve_user_ids"))
    else:
        claim_pool = [u for u in await users_with_role(db, "KEEPER") if has_perm(u, "recon:confirm")]
        if not claim_pool:
            claim_pool = await users_with_role(db, "ADMIN")
        resolve_pool = [u for u in await users_with_role(db, "FINANCE") if has_perm(u, "recon:close")]
        if not resolve_pool:
            resolve_pool = await users_with_role(db, "ADMIN")

    per_user: dict[int, dict] = {}
    user_cache: dict[int, User] = {}

    def _slot(u: User) -> dict:
        user_cache[u.id] = u
        return per_user.setdefault(u.id, {"claim": [], "resolve": [], "escalate": []})

    def _include(u: User, scene: str, item: DocRecon | Todo, record_id: int) -> None:
        # 同一人在不同单据的权限不同，必须先逐单过滤再计数、生成摘要及折叠卡片。
        if can_view(u, record_id):
            _slot(u)[scene].append(item)
        else:
            excluded_ids.add(u.id)

    # 待对账确认：优先发给经手领料对账员本人；无归属则发领料对账员池
    for r in claim_recons:
        if cfg.get("recipient_mode") == "default" and r.owner_id:
            owner = direct.get(r.owner_id)
            valid_owner = owner and has_perm(owner, "recon:confirm") and can_view(owner, r.id)
            targets = {owner.id: owner} if valid_owner else {u.id: u for u in claim_pool}
        else:
            targets = {u.id: u for u in claim_pool}
        for u in extra_users:
            targets[u.id] = u
        for u in targets.values():
            _include(u, "claim", r, r.id)

    # 待关账复核
    for r in resolve_recons:
        targets = {u.id: u for u in resolve_pool}
        for u in extra_users:
            targets[u.id] = u
        for u in targets.values():
            _include(u, "resolve", r, r.id)

    # 超时升级 / 三级挂账
    for t in escalate_todos:
        targets: dict[int, User] = {}
        u = direct.get(t.user_id)
        if u:
            targets[u.id] = u
        for ex in extra_users:
            targets[ex.id] = ex
        for tu in targets.values():
            _include(tu, "escalate", t, t.ref_id)

    total_items = len(claim_recons) + len(resolve_recons) + len(escalate_todos)
    if total_items == 0 and not blocked and not cfg.get("skip_when_empty", True):
        fallback_users: dict[int, User] = {}
        if scenes.get("claim"):
            for u in claim_pool:
                fallback_users[u.id] = u
        if scenes.get("resolve"):
            for u in resolve_pool:
                fallback_users[u.id] = u
        for u in extra_users:
            fallback_users[u.id] = u
        for u in fallback_users.values():
            if has_perm(u, "recon:view"):
                _slot(u)
            else:
                excluded_ids.add(u.id)

    url = _card_url(cfg.get("link_path") or "/recon")
    prefix = cfg.get("title_prefix") or ""
    btn = cfg.get("btn_text") or "查看"
    max_items = max(1, int(cfg.get("digest_max_items") or 5))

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

        bucket = per_user[uid]
        c_list: list[DocRecon] = bucket["claim"]
        r_list: list[DocRecon] = bucket["resolve"]
        e_list: list[Todo] = bucket["escalate"]

        signatures[str(uid)] = recipient_signature(u.wecom_userid, [
            ("doc", r.id, r.erp_doc_no, r.state, r.check_status, r.issue_count, r.owner_id)
            for r in c_list + r_list
        ] + [
            ("escalate", t.id, t.ref_id, t.level, t.is_notice, t.title)
            for t in e_list
        ])
        uniq_ids = {r.id for r in c_list} | {r.id for r in r_list}
        if not uniq_ids and not e_list:
            title = _prefixed_title(prefix, f"对账正常（{now:%m-%d %H:%M} 无待处理单据）")
            desc = f"截至 {now:%Y-%m-%d %H:%M}，当前无待确认或待关账的对账单据。\n点击进入对账关账页查看详情。"
            diff_count = 0
        else:
            count_for_title = len(uniq_ids) if uniq_ids else len(e_list)
            title = _prefixed_title(prefix, f"单据对账汇总（共 {count_for_title} 单）")
            parts: list[str] = []
            if c_list:
                parts.append(f"待对账异常 {len(c_list)} 单")
            if r_list:
                parts.append(f"待关账复核 {len(r_list)} 单")
            if e_list:
                parts.append(f"升级督办 {len(e_list)} 条")
            lines = [f"{' · '.join(parts)}（{now:%m-%d %H:%M}）"]

            shown: list[DocRecon] = []
            seen_rids: set[int] = set()
            for r in c_list + r_list:
                if r.id not in seen_rids:
                    seen_rids.add(r.id)
                    shown.append(r)

            item_lines: list[str] = []
            for r in shown[:max_items]:
                item_lines.append(_recon_brief(r))
            if len(item_lines) < max_items and e_list:
                for t in e_list[: max_items - len(item_lines)]:
                    item_lines.append(t.title[:40])

            for idx, txt in enumerate(item_lines, start=1):
                lines.append(f"{idx}. {txt}")

            total_listed = len(shown) if shown else len(e_list)
            if total_listed > len(item_lines):
                lines.append(f"……另有 {total_listed - len(item_lines)} 项，点击进入系统处理")
            else:
                lines.append("点击直接进入系统处理")
            desc = "\n".join(lines)[:250]
            diff_count = count_for_title

        messages.append({
            "user_id": u.id,
            "user_name": u.name,
            "wecom_userid": u.wecom_userid,
            "title": title,
            "description": desc,
            "url": url,
            "btn_text": btn,
            "diff_count": diff_count,
            "claim_count": len(c_list),
            "resolve_count": len(r_list),
            "escalate_count": len(e_list),
        })

    return {
        "matched_diffs": len(matched_recons),
        "recipient_warnings": _recipient_warnings(cfg),
        "excluded_recipient_count": len(excluded_ids),
        "claim_count": len(claim_recons),
        "resolve_count": len(resolve_recons),
        "escalate_count": len(escalate_todos),
        "signature": signature,
        "_recipient_signatures": signatures,
        "messages": messages,
        "unlinked_recipients": unlinked,
    }


async def preview_digest(db: AsyncSession, draft_config: dict | None = None, *, reviewer_id: int | None = None) -> dict:
    """预览当前汇总消息卡效果（不发企微、不落库；支持用前端未保存草稿预览）。"""
    cfg = normalize_config(draft_config, strict=True) if draft_config is not None else await get_config(db)
    from .send_review import review_fields
    payload = await build_digest_payload(db, cfg)
    skip_reason = None
    if not payload["messages"] and payload["recipient_warnings"]:
        skip_reason = "请先修正存在全员误发风险的接收岗位"
    elif payload["matched_diffs"] == 0 and payload["escalate_count"] == 0 and cfg.get("skip_when_empty", True):
        skip_reason = "当前无符合条件的未平对账差异（已开启「无差异跳过」）"
    elif not payload["messages"]:
        skip_reason = "没有可推送的企微接收人，请检查接收人、对账查看权限和企微账号绑定"
    return {
        "configured": settings.wecom_enabled,
        **review_fields("recon", cfg, payload, reviewer_id),
        "matched_diffs": payload["matched_diffs"],
        "recipient_warnings": payload["recipient_warnings"],
        "excluded_recipient_count": payload["excluded_recipient_count"],
        "claim_count": payload["claim_count"],
        "resolve_count": payload["resolve_count"],
        "escalate_count": payload["escalate_count"],
        "recipient_count": len(payload["messages"]),
        "skip_reason": skip_reason,
        "messages": payload["messages"],
        "unlinked_recipients": payload["unlinked_recipients"],
    }


async def send_digest(
    db: AsyncSession,
    *,
    force: bool = False,
    draft_config: dict | None = None,
    confirm_token: str | None = None,
    client: WeComClient | None = None,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict | None:
    """发送定时汇总消息卡。force=False 按网页时间计划触发；force=True 为管理员手动立即发送一次。"""
    if not settings.wecom_enabled:
        if force:
            raise BizError("未配置企业微信（请先在 .env 填写 WECOM_CORP_ID、WECOM_AGENT_ID、WECOM_SECRET）")
        return None

    cfg = normalize_config(draft_config, strict=True) if draft_config is not None else await get_config(db)
    jr = await _job(db)
    now = clock.now()

    slot: str | None = None
    if not force:
        if not cfg.get("enabled") or cfg.get("mode") != "digest":
            return {"skipped": "未开启定时汇总推送"}
        slot = due_digest_slot(cfg, jr, now)
        if slot is None:
            return {"skipped": "未到定时推送时间"}

    payload = await build_digest_payload(db, cfg)
    return await deliver_digest(
        db, "recon", cfg, payload, job=jr, slot=slot, now=now, interval_slack=INTERVAL_SLACK,
        force=force, confirm_token=confirm_token, client=client, client_factory=client_factory,
        send_card=send_card_message,
    )


async def run_scheduled_jobs(
    db: AsyncSession,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict | None:
    """每 15 分钟调度入口：顺延实时卡片补发 + 定时汇总按点推送。"""
    if not settings.wecom_enabled:
        return None
    out: dict = {}
    deferred = await flush_deferred(db, client_factory=client_factory)
    if deferred.get("sent") or deferred.get("failed") or deferred.get("cleared") or deferred.get("deferred"):
        out["deferred"] = deferred
    cfg = await get_config(db)
    if cfg.get("enabled") and cfg.get("mode") == "digest":
        out["digest"] = await send_digest(db, force=False, client_factory=client_factory)
    return out or None


async def status(db: AsyncSession) -> dict:
    """前端「对账关账」状态条与配置弹窗所需的完整配置、元数据与运行状态。"""
    cfg = await get_config(db)
    row = await db.get(SysSetting, CONFIG_KEY)
    jr = await get_job(db, DIGEST_JOB)
    nxt = next_digest_run(cfg, jr)
    last_result = None
    if jr and jr.last_result:
        try:
            last_result = json.loads(jr.last_result)
        except ValueError:
            last_result = None

    wait_count = sum(
        1
        for t in (await db.scalars(select(Todo).where(
            Todo.push_state == "WAIT",
            Todo.ref_id.in_(select(DocRecon.id).where(DocRecon.erp_doc_id.in_(managed_recon_doc_ids()))),
        ))).all()
        if is_recon_diff_todo(t)
    )
    open_claim = await db.scalar(
        select(func.count()).select_from(DocRecon).where(
            DocRecon.erp_doc_id.in_(managed_recon_doc_ids()), DocRecon.state == "PENDING", DocRecon.issue_count > 0
        )
    ) or 0
    open_resolve = await db.scalar(
        select(func.count()).select_from(DocRecon).where(
            DocRecon.erp_doc_id.in_(managed_recon_doc_ids()), DocRecon.state == "CONFIRMED"
        )
    ) or 0

    updated_by_name = None
    if row and row.updated_by:
        u = await db.get(User, row.updated_by)
        updated_by_name = u.name if u else None

    return {
        "configured": settings.wecom_enabled,
        "public_url_configured": bool(settings.public_url),
        "scheduler": settings.enable_scheduler,
        "config": cfg,
        "blocked_scenes": sorted(_blocked_scenes(cfg)),
        "recipient_warnings": _recipient_warnings(cfg),
        "in_window_now": is_in_window(cfg),
        "pending_wait_count": wait_count,
        "open_diff_stats": {"claim": open_claim, "resolve": open_resolve, "total": open_claim + open_resolve},
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
        "last_key": jr.last_key if jr else None,
        "last_result": last_result,
        "next_run_at": nxt.isoformat(sep=" ", timespec="minutes") if nxt else None,
        "updated_at": row.updated_at.isoformat(sep=" ", timespec="seconds") if row and row.updated_at else None,
        "updated_by": updated_by_name,
        "options": {
            "intervals": list(INTERVALS),
            "weekdays": WEEKDAY_OPTIONS,
            "diff_kinds": [{"code": k, "name": v} for k, v in DIFF_KIND_LABELS.items()],
            "roles": [{"code": k, "name": v} for k, v in ROLES.items() if k != "USER"],
            "link_presets": LINK_PRESETS,
        },
    }

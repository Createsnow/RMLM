"""金蝶单据同步：定时（网页上设置开关与间隔，默认每 15 分钟）从金蝶只读拉取领料 / 退料 / 报废 / A 转 B / 调整单，写入单据镜像，
再按非作废出库单备注里的申请号匹配已审核并接单的申请，唯一匹配时自动生成领用行。

规则：
- 按单据号对齐：没有则新建（来源 API）；已有则更新过账状态、备注和各行数量、单价、项目号；
- 金蝶里删掉的行，镜像里数量置 0（保留历史引用），由对账发现差额；
- 已关账月份的单据在金蝶里被改，不改镜像，派待办给领料专员和管理员；
- 增量：按金蝶"修改日期"，领料其他出库单水位记在 sys_setting（job:k3_docs），退废其他入库单水位独立记在 job:k3_docs_in，
  下次从各自水位往前回退 10 分钟再拉，避免漏单；
- 自动同步的开关与间隔在网页「金蝶单据 → 自动同步设置」修改（管理员），存 sys_setting；
- 首次同步（还没有水位）和手动全量同步不拉全部历史，只拉起始日期之后修改过的单据：
  K3_SYNC_START_DATE 固定日期优先，不填为今天往前 K3_SYNC_START_MONTHS 个月（默认 3 个月）；
- 研发领料 = 其他出库单中单据类型为"研发测试其他出库单""客供领料其他出库单"的（K3_LL_BILL_TYPES），在 k3cloud.K3CloudReader.fetch_docs；
- 退料 / 报废 = 其他入库单 STK_MISCELLANEOUS，自动增量拉取（k3cloud.K3CloudReader.fetch_in_docs）：K3_TL_BILL_TYPES 为空时不筛选单据类型，
  命中 K3_BF_BILL_TYPES（默认「报废品其他入库单」）归类为 BF，其余归类为 TL；同时保留按单号即时取单（fetch_one）；
  A 转 B、调整单一期不接，手工录入 / Excel 导入。
"""
from __future__ import annotations

import calendar
import inspect
import json
import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....core import clock
from ....core.config import settings
from ....core.errors import BizError
from ....db.models import ErpDoc, ErpLine, LedgerLine, Material, SysSetting
from ....platform.common import D, JobState, add_todo, close_todos, get_job, period_of, put_job, setting_set, users_with_role
from ....platform.k3cloud import MIS_IN, MIS_OUT, doc_filter
from ....platform.queries import list_period_closes, period_closed
from ...ledger import api as ledger
from ...master import api as master_sync
from ...master.api import make_reader
from . import erp

log = logging.getLogger("rmlm.sync")

JOB = "k3_docs"
JOB_IN = "k3_docs_in"
OVERLAP = timedelta(minutes=10)

# 自动同步：开关与间隔在网页「金蝶单据 → 自动同步设置」里改，存 sys_setting。
# 调度器每 15 分钟巡检一次，所以间隔只能是 15 分钟的整数倍；默认开启、每 15 分钟（与原来一致）。
AUTO_KEY = "k3_doc_auto"
INTERVAL_KEY = "k3_doc_interval"
INTERVALS = (15, 30, 60, 120, 240, 480, 720, 1440)
DEFAULT_INTERVAL = 15
# 巡检本身有几秒到几十秒的抖动：差 2 分钟以内也算到点，免得 15 分钟间隔被拖成 30 分钟
SLACK = timedelta(minutes=2)


def _months_ago(d: date, months: int) -> date:
    """d 往前 months 个月的同一天；目标月没有这一天时取月末（如 5-31 往前 3 个月 = 2-28 / 2-29）。"""
    y, m0 = divmod(d.year * 12 + d.month - 1 - months, 12)
    return date(y, m0 + 1, min(d.day, calendar.monthrange(y, m0 + 1)[1]))


def _prev_month_first(d: date) -> date:
    """返回 d 上个月的 1 日（如 2026-12-16 → 2026-11-01），覆盖整个上月与本月至今。"""
    y, m0 = divmod(d.year * 12 + d.month - 2, 12)
    return date(y, m0 + 1, 1)


def start_since() -> datetime:
    """首次 / 默认全量同步的起始时间（当天 0 点）：
    K3_SYNC_START_DATE 固定日期优先，否则今天往前 K3_SYNC_START_MONTHS 个月（默认 3 个月）。"""
    raw = settings.k3_sync_start_date
    if raw:
        try:
            return datetime.combine(date.fromisoformat(raw), datetime.min.time())
        except ValueError:
            raise BizError(f"K3_SYNC_START_DATE 格式不对：{raw}，应为 YYYY-MM-DD，如 2026-08-26") from None
    return datetime.combine(_months_ago(clock.today(), max(settings.k3_sync_start_months, 0)), datetime.min.time())


def default_sync_range() -> tuple[date, date]:
    """默认同步时间范围：(起始日期, 今天)，默认今天往前 K3_SYNC_START_MONTHS 个月（3 个月）。"""
    try:
        s_date = start_since().date()
    except BizError:
        s_date = _months_ago(clock.today(), 3)
    return s_date, clock.today()


def _parse_bill_nos(raw: list[str] | str | None) -> list[str]:
    """解析单个或多个单据号（支持换行、空格、中英文逗号、分号、顿号分隔），去重保序。"""
    if not raw:
        return []
    parts = [raw] if isinstance(raw, str) else list(raw)
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        for tok in re.split(r"[\s,，;；、]+", str(p or "").strip()):
            no = tok.strip()
            if no and no not in seen:
                seen.add(no)
                out.append(no)
    return out


async def _maybe(val):
    return await val if inspect.isawaitable(val) else val


async def _call_reader(fn, *args, **kwargs):
    """兼容真实 K3CloudReader 与测试假读取器：仅传入目标方法声明接收的关键字参数。"""
    sig = inspect.signature(fn)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    filtered = kwargs if has_varkw else {k: v for k, v in kwargs.items() if k in sig.parameters}
    return await _maybe(fn(*args, **filtered))


async def _job(db: AsyncSession, name: str = JOB) -> JobState:
    return await get_job(db, name) or JobState(name=name)


def _resolve_since(jr: JobState, full: bool) -> tuple[bool, datetime]:
    """根据水位与 full 标志计算本次同步的 (是否增量, since 下限)。"""
    since = None
    if not full and jr.last_key:
        try:
            since = datetime.fromisoformat(jr.last_key) - OVERLAP
        except ValueError:
            since = None
    if since is not None:
        return True, since
    return False, start_since()


async def auto_settings(db: AsyncSession) -> dict:
    """自动同步设置：{"enabled": bool, "interval": 分钟}。没设置过时取默认（开启、15 分钟）。"""
    rows = {r.key: r.value for r in (await db.scalars(select(SysSetting).where(SysSetting.key.in_((AUTO_KEY, INTERVAL_KEY))))).all()}
    try:
        interval = int(rows.get(INTERVAL_KEY) or DEFAULT_INTERVAL)
    except ValueError:
        interval = DEFAULT_INTERVAL
    return {"enabled": rows.get(AUTO_KEY, "1") == "1",
            "interval": interval if interval in INTERVALS else DEFAULT_INTERVAL}


async def save_auto_settings(db: AsyncSession, user_id: int, enabled: bool, interval: int) -> dict:
    if interval not in INTERVALS:
        raise BizError(f"同步间隔只能选 {'、'.join(str(i) for i in INTERVALS)} 分钟")
    for key, value in ((AUTO_KEY, "1" if enabled else "0"), (INTERVAL_KEY, str(interval))):
        await setting_set(db, key, value, updated_by=user_id)
    return await auto_settings(db)


def _next_run(jr: JobState | None, auto: dict) -> datetime | None:
    """预计下次自动同步时间（在这个时间之后的第一次巡检执行，最多再晚 15 分钟）。"""
    if not auto["enabled"]:
        return None
    if jr is None or jr.last_run_at is None:
        return clock.now()
    return jr.last_run_at + timedelta(minutes=auto["interval"])


def _next_sync_since(jr: JobState | None) -> tuple[str, datetime | None]:
    """计算下一次同步实际使用的 FModifyDate 下限，返回 (incremental|initial, since)。"""
    if jr and jr.last_key:
        try:
            return "incremental", datetime.fromisoformat(jr.last_key) - OVERLAP
        except ValueError:
            pass
    try:
        return "initial", start_since()
    except BizError:
        return "initial", None


def _filter_summary(jr: JobState | None, jr_in: JobState | None = None) -> dict:
    """汇总当前 ERP 单据筛选字段及生效值（供 ERP 单据页实时展示）。"""
    mode, next_since = _next_sync_since(jr)
    mode_in, next_since_in = _next_sync_since(jr_in)
    use_org = settings.k3_use_org
    bill_types = list(settings.k3_ll_bill_types)
    tl_types = list(settings.k3_tl_bill_types)
    next_since_str = next_since.isoformat(sep=" ", timespec="seconds") if next_since else None
    next_since_in_str = next_since_in.isoformat(sep=" ", timespec="seconds") if next_since_in else None
    start_date_str = _start_date_text()
    if settings.k3_sync_start_date:
        start_rule = f"固定起始日期 K3_SYNC_START_DATE={settings.k3_sync_start_date}"
    else:
        start_rule = f"近 {max(settings.k3_sync_start_months, 0)} 个月（K3_SYNC_START_MONTHS={settings.k3_sync_start_months}，{start_date_str or '—'} 起）"

    if mode == "incremental" and jr and jr.last_key and next_since_str:
        modify_desc = f">= {next_since_str}（增量水位 {jr.last_key} 回退 10 分钟；全量按 {start_rule}）"
    else:
        modify_desc = f">= {next_since_str or '—'}（首次/全量：{start_rule}）"

    if mode_in == "incremental" and jr_in and jr_in.last_key and next_since_in_str:
        modify_desc_in = f">= {next_since_in_str}（增量水位 {jr_in.last_key} 回退 10 分钟；全量按 {start_rule}）"
    else:
        modify_desc_in = f">= {next_since_in_str or '—'}（首次/全量：{start_rule}）"

    if tl_types:
        in_bt_display = f"{'、'.join(tl_types)}（统一同步为退库单 TL）"
    else:
        in_bt_display = "不筛选（全部满足源单条件的其他入库单均统一同步为退库单 TL）"

    return {
        "k3_batch": {
            "form_id": MIS_OUT,
            "form_name": "其他出库单",
            "doc_type": "LL",
            "fields": [
                {
                    "field": "FormId",
                    "label": "金蝶表单",
                    "value": MIS_OUT,
                    "display": f"{MIS_OUT}（其他出库单 → 映射为领料出库单 LL）",
                },
                {
                    "field": "FDocumentStatus",
                    "label": "单据状态",
                    "value": "ALL",
                    "display": "不限（含作废单）。申请审核通过并接单后，可绑定未作废的出库单。金蝶审核生效后才能签收。",
                },
                {
                    "field": "FStockOrgId.FNumber",
                    "label": "库存组织",
                    "value": use_org or None,
                    "display": f"{use_org}（来自 K3_USE_ORG）" if use_org else "不限组织（K3_USE_ORG 为空）",
                },
                {
                    "field": "FBillTypeID.FName / FBillTypeID.FNumber",
                    "label": "单据类型",
                    "value": bill_types,
                    "display": "、".join(bill_types) if bill_types else "不筛选（同步全部其他出库单）",
                },
                {
                    "field": "FModifyDate",
                    "label": "修改日期",
                    "value": next_since_str,
                    "mode": mode,
                    "display": modify_desc,
                },
            ],
            "filter_string": doc_filter(use_org, bill_types, next_since),
        },
        "k3_batch_in": {
            "form_id": MIS_IN,
            "form_name": "其他入库单",
            "doc_types": ["TL"],
            "tl_bill_types": tl_types,
            "fields": [
                {
                    "field": "FormId",
                    "label": "金蝶表单",
                    "value": MIS_IN,
                    "display": f"{MIS_IN}（其他入库单 → 统一映射为退库单 TL，含良品退库与报废退库）",
                },
                {
                    "field": "FDocumentStatus",
                    "label": "单据状态",
                    "value": "ALL",
                    "display": "不限（暂存/创建/审核中/已审核/重新审核及作废均同步；仅已审核 C 且未作废的参与退库核销与对账）",
                },
                {
                    "field": "FStockOrgId.FNumber",
                    "label": "库存组织",
                    "value": use_org or None,
                    "display": f"{use_org}（来自 K3_USE_ORG）" if use_org else "不限组织（K3_USE_ORG 为空）",
                },
                {
                    "field": "FBillTypeID.FName / FBillTypeID.FNumber",
                    "label": "单据类型",
                    "value": tl_types,
                    "display": in_bt_display,
                },
                {
                    "field": "FSrcBillTypeId",
                    "label": "源单绑定过滤",
                    "value": MIS_OUT if settings.k3_in_only_linked_ll else None,
                    "display": (
                        f"仅同步源单为 {MIS_OUT}（其他出库单）且源单属于研发领料类型（K3_LL_BILL_TYPES）的单据（K3_IN_ONLY_LINKED_LL=1）"
                        if settings.k3_in_only_linked_ll
                        else "不按源单过滤（K3_IN_ONLY_LINKED_LL=0）"
                    ),
                },
                {
                    "field": "FModifyDate",
                    "label": "修改日期",
                    "value": next_since_in_str,
                    "mode": mode_in,
                    "display": modify_desc_in,
                },
            ],
            "only_linked_ll": settings.k3_in_only_linked_ll,
            "filter_string": doc_filter(
                use_org,
                tl_types,
                next_since_in,
                src_bill_type=MIS_OUT if settings.k3_in_only_linked_ll else "",
            ),
        },
        "k3_fetch_one": {
            "forms": [MIS_OUT, MIS_IN],
            "doc_types": ["LL", "AB", "TL"],
            "fields": [
                {
                    "field": "FormId",
                    "label": "金蝶表单",
                    "value": [MIS_OUT, MIS_IN],
                    "display": f"自动识别：QTCK 开头查 {MIS_OUT}（其他出库单 → LL），QTRK 开头查 {MIS_IN}（其他入库单 → TL），其余依次查两表",
                },
                {
                    "field": "FStockOrgId.FNumber",
                    "label": "库存组织",
                    "value": use_org or None,
                    "display": f"{use_org}（来自 K3_USE_ORG）" if use_org else "不限组织",
                },
                {
                    "field": "FBillNo",
                    "label": "单据编号",
                    "value": "精确匹配输入单号",
                    "display": "支持单个或多个单号精确同步（不限单据状态、单据类型与修改日期）",
                },
            ],
        },
        "page_query": {
            "limit": 300,
            "order": "id DESC",
            "fields": [
                {
                    "field": "doc_type",
                    "label": "单据类型",
                    "options": ["LL", "AB", "TL"],
                    "display": "全部 / LL 领料出库单 / AB A 转 B 单 / TL 退库单（其他入库单）",
                },
                {
                    "field": "erp_bill_type",
                    "label": "金蝶单据类型",
                    "display": "按金蝶原始单据类型名称筛选（如研发测试其他出库单、客供领料其他出库单、标准其他出库单等）",
                },
                {
                    "field": "erp_doc_status",
                    "label": "金蝶状态",
                    "options": ["Z", "A", "B", "C", "D"],
                    "display": "全部 / Z 暂存 / A 创建 / B 审核中 / C 已审核 / D 重新审核 / CANCELLED 已作废",
                },
                {
                    "field": "q",
                    "label": "关键字",
                    "targets": ["no", "erp_bill_type", "remark", "src_bill_no"],
                    "display": "模糊匹配单据号（no）、金蝶类型（erp_bill_type）、源单编号（src_bill_no）、物料或备注（remark）",
                },
            ],
        },
    }


async def status(db: AsyncSession) -> dict:
    jr = await get_job(db, JOB)
    jr_in = await get_job(db, JOB_IN)
    auto = await auto_settings(db)
    nxt = _next_run(jr, auto)
    def_from, def_to = default_sync_range()
    return {
        "configured": settings.k3_enabled,
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
        "watermark": jr.last_key if jr else None,
        "watermark_in": jr_in.last_key if jr_in else None,
        "last_result": json.loads(jr.last_result) if jr and jr.last_result else None,
        "last_result_in": json.loads(jr_in.last_result) if jr_in and jr_in.last_result else None,
        "scheduler": settings.enable_scheduler,
        "auto": {**auto, "options": list(INTERVALS),
                 "next_run_at": nxt.isoformat(sep=" ", timespec="minutes") if nxt else None},
        "start_date": _start_date_text(),
        "default_date_from": def_from.isoformat(),
        "default_date_to": def_to.isoformat(),
        "filters": _filter_summary(jr, jr_in),
    }


def _start_date_text() -> str | None:
    try:
        return start_since().date().isoformat()
    except BizError:
        return None


async def auto_due(db: AsyncSession) -> bool:
    """到了自动同步的时间没有：关闭了不同步；从没同步过立即同步；否则距上次同步（含手动）满间隔才同步。"""
    auto = await auto_settings(db)
    if not auto["enabled"]:
        return False
    jr = await get_job(db, JOB)
    if jr is None or jr.last_run_at is None:
        return True
    return clock.now() - jr.last_run_at >= timedelta(minutes=auto["interval"]) - SLACK


def _dec(v):
    return D(v) if v not in (None, "") else None


def _norm_dt(v) -> datetime | None:
    if isinstance(v, str) and v.strip():
        try:
            return datetime.fromisoformat(v.strip()).replace(microsecond=0)
        except ValueError:
            return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0)
    return None


def _int_opt(v) -> int | None:
    if v in (None, ""):
        return None
    try:
        n = int(v)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _str_opt(v) -> str | None:
    s = "" if v is None else str(v).strip()
    return s or None


def _doc_date_of(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and v.strip():
        try:
            return date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def _start_date_or_none() -> date | None:
    try:
        return start_since().date()
    except BizError:
        return None


async def _update(
    db: AsyncSession,
    doc: ErpDoc,
    row: dict,
    *,
    ref_backfill: bool = False,
    promote_api: bool = False,
    materials_by_code: dict[str, Material] | None = None,
    closed_periods: set[str] | None = None,
    existing_lines: dict[int, ErpLine] | None = None,
    bound_line_ids: set[int] | None = None,
) -> bool:
    """把金蝶上的最新内容同步到已有单据镜像，返回是否有变化。
    绝不修改本系统对账人员确认的 posted 过账状态，只同步金蝶单据状态、作废状态、单据类型、修改时间、备注、明细行与源单绑定关系。"""
    want_lines = {int(ln.get("line_no") or i): ln for i, ln in enumerate(row.get("lines") or [], start=1)}
    if existing_lines is not None:
        have = existing_lines
    else:
        have = {ln.line_no: ln for ln in (await db.scalars(select(ErpLine).where(ErpLine.doc_id == doc.id))).all()}
    was_approved = doc.erp_approved
    changes: list[tuple] = []
    # 纯源单/内码元数据从空值补齐不改变数量、金额与状态，已关账月份也允许无损回填以打通追溯
    only_meta_backfill = True
    # 之前按源单补拉的 API_REF 单据若已进入正常同步窗口或由用户显式同步，动态晋升为 API
    win_start = _start_date_or_none()
    if not ref_backfill and doc.source == "API_REF" and (promote_api or win_start is None or doc.doc_date >= win_start):
        changes.append(("promote_source", "API"))
        only_meta_backfill = False
    if "erp_doc_status" in row:
        new_st = (str(row.get("erp_doc_status") or "").strip().upper()) or None
        if new_st != doc.erp_doc_status:
            changes.append(("erp_doc_status", new_st))
            only_meta_backfill = False
    if "erp_cancel_status" in row:
        new_cancel = (str(row.get("erp_cancel_status") or "").strip().upper()) or None
        if new_cancel != doc.erp_cancel_status:
            changes.append(("erp_cancel_status", new_cancel))
            only_meta_backfill = False
    if "erp_bill_type" in row or "bill_type" in row:
        new_bt = (str(row.get("erp_bill_type") or row.get("bill_type") or "").strip()) or None
        if new_bt != doc.erp_bill_type:
            changes.append(("erp_bill_type", new_bt))
            only_meta_backfill = False
    if "erp_modified_at" in row or "modified_at" in row:
        raw_mod = row.get("erp_modified_at") if "erp_modified_at" in row else row.get("modified_at")
        new_mod = _norm_dt(raw_mod)
        if new_mod != _norm_dt(doc.erp_modified_at):
            changes.append(("erp_modified_at", new_mod))
            only_meta_backfill = False
    remark = row.get("remark")
    if (remark or None) != (doc.remark or None):
        changes.append(("remark", remark))
        only_meta_backfill = False
    for no, ln in want_lines.items():
        code = str(ln.get("material_code") or "").strip()
        if materials_by_code is not None:
            m = materials_by_code.get(code)
            if m is None and code:
                m = materials_by_code.get(code.casefold())
        else:
            m = await db.scalar(select(Material).where(Material.code == code))
        if not m:
            raise BizError(f"第 {no} 行物料编码不存在：{code}")
        qty, price, proj = D(ln.get("qty")), _dec(ln.get("unit_price")), ln.get("project_code")
        erp_entry_id = _int_opt(ln.get("erp_entry_id")) if "erp_entry_id" in ln else None
        src_bill_type = _str_opt(ln.get("src_bill_type")) if "src_bill_type" in ln else None
        src_bill_no = _str_opt(ln.get("src_bill_no")) if "src_bill_no" in ln else None
        src_entry_id = _int_opt(ln.get("src_entry_id")) if "src_entry_id" in ln else None
        cur = have.get(no)
        if cur is None:
            changes.append(("add", no, m.id, qty, price, proj,
                            erp_entry_id, src_bill_type, src_bill_no, src_entry_id))
            only_meta_backfill = False
        else:
            biz_changed = (cur.material_id, D(cur.qty), _dec(cur.unit_price), cur.project_code) != (m.id, qty, price, proj)
            # 只有传入了对应键才参与动态对比与更新（兼容不含这些键的旧测试/手工数据）
            next_entry = erp_entry_id if "erp_entry_id" in ln else cur.erp_entry_id
            next_src_type = src_bill_type if "src_bill_type" in ln else cur.src_bill_type
            next_src_no = src_bill_no if "src_bill_no" in ln else cur.src_bill_no
            next_src_entry = src_entry_id if "src_entry_id" in ln else cur.src_entry_id
            meta_changed = (
                cur.erp_entry_id, cur.src_bill_type, cur.src_bill_no, cur.src_entry_id
            ) != (next_entry, next_src_type, next_src_no, next_src_entry)
            if biz_changed or meta_changed:
                if biz_changed:
                    only_meta_backfill = False
                elif any(
                    old is not None and old != new
                    for old, new in (
                        (cur.erp_entry_id, next_entry),
                        (cur.src_bill_type, next_src_type),
                        (cur.src_bill_no, next_src_no),
                        (cur.src_entry_id, next_src_entry),
                    )
                ):
                    only_meta_backfill = False
                changes.append(("line", cur, m.id, qty, price, proj,
                                next_entry, next_src_type, next_src_no, next_src_entry))
    for no, cur in have.items():
        if no not in want_lines and D(cur.qty) != 0:
            changes.append(("line", cur, cur.material_id, D(0), _dec(cur.unit_price),
                            cur.project_code, cur.erp_entry_id, cur.src_bill_type, cur.src_bill_no, cur.src_entry_id))
            only_meta_backfill = False
    if not changes:
        return False

    async def _is_line_bound(lid: int) -> bool:
        if bound_line_ids is not None:
            return lid in bound_line_ids
        return await erp.line_bound(db, lid)

    is_unbound_ref = doc.source == "API_REF" and not any([await _is_line_bound(cur.id) for cur in have.values()])
    is_closed = (
        period_of(doc.doc_date) in closed_periods
        if closed_periods is not None
        else await period_closed(db, doc.doc_date)
    )
    if not only_meta_backfill and not is_unbound_ref and is_closed:
        raise BizError(f"{doc.doc_date:%Y-%m} 已关账，金蝶里修改了该月单据，无法自动同步")
    for c in changes:
        if c[0] == "line":
            cur, mid = c[1], c[2]
            if mid != cur.material_id and await _is_line_bound(cur.id):
                raise BizError(f"第 {cur.line_no} 行已生成领用行，金蝶里不能再换物料，请领料专员核对")
    async with db.begin_nested():
        for c in changes:
            if c[0] == "promote_source":
                doc.source = c[1]
            elif c[0] == "erp_doc_status":
                doc.erp_doc_status = c[1]
            elif c[0] == "erp_cancel_status":
                doc.erp_cancel_status = c[1]
            elif c[0] == "erp_bill_type":
                doc.erp_bill_type = c[1]
            elif c[0] == "erp_modified_at":
                doc.erp_modified_at = c[1]
            elif c[0] == "remark":
                doc.remark = c[1]
            elif c[0] == "add":
                _, no, mid, qty, price, proj, erp_entry_id, src_bill_type, src_bill_no, src_entry_id = c
                new_ln = ErpLine(
                    doc_id=doc.id,
                    line_no=no, material_id=mid, qty=qty, unit_price=price, project_code=proj,
                    erp_entry_id=erp_entry_id, src_bill_type=src_bill_type,
                    src_bill_no=src_bill_no, src_entry_id=src_entry_id,
                )
                db.add(new_ln)
                have[no] = new_ln
            else:
                _, cur, mid, qty, price, proj, next_entry, next_src_type, next_src_no, next_src_entry = c
                cur.material_id, cur.qty, cur.unit_price, cur.project_code = mid, qty, price, proj
                cur.erp_entry_id = next_entry
                cur.src_bill_type = next_src_type
                cur.src_bill_no = next_src_no
                cur.src_entry_id = next_src_entry
        now_approved = doc.erp_approved
        if was_approved and not now_approved:
            # 金蝶反审核 / 作废：已签收的领用行、已做的分摊仍在，对账会把差额列进差异池；先提醒领料专员核对
            for u in await ledger.duty_users(db, "KEEPER", "erp:view"):
                await add_todo(db, u.id, "ERP_UNPOSTED", f"金蝶单据 {doc.no} 已反审核或作废，请核对中台已签收 / 已分摊的明细",
                               "erpdoc", doc.id, due_hours=48, dedupe=True)
        elif now_approved:
            await close_todos(db, "erpdoc", doc.id, ("ERP_UNPOSTED",))
        await db.flush()
        await erp.after_doc_change(db, doc)
    return True


async def _ensure_materials(db: AsyncSession, rows: list[dict], reader) -> dict:
    """单据入库前自动按编码补齐本地缺失的物料（含历史单据引用的已禁用物料，建入后置为停用）。"""
    codes = sorted({str(ln.get("material_code") or "").strip()
                    for row in rows for ln in (row.get("lines") or [])} - {""})
    if not codes:
        return {"missing": 0, "created": 0}
    existing: set[str] = set()
    for i in range(0, len(codes), 500):
        existing.update((await db.scalars(select(Material.code).where(Material.code.in_(codes[i:i + 500])))).all())
    existing_cf = {c.casefold() for c in existing}
    missing = [c for c in codes if c not in existing and c.casefold() not in existing_cf]
    if not missing:
        return {"missing": 0, "created": 0}
    fetch_by_codes = getattr(reader, "fetch_materials_by_codes", None)
    if not callable(fetch_by_codes):
        return {"missing": len(missing), "created": 0}
    mat_rows = await _maybe(fetch_by_codes(missing))
    if not mat_rows:
        return {"missing": len(missing), "created": 0}
    st = await master_sync.apply_materials(db, mat_rows, include_forbidden=True)
    log.info("doc sync auto-backfilled %d/%d missing material(s)", st["created"], len(missing))
    return {"missing": len(missing), "created": st["created"]}


async def _notify_sync_errors(db: AsyncSession, errors: list[str]) -> None:
    if not errors:
        return
    n = len(errors)
    first = errors[0]
    log.warning("doc sync skipped %d doc(s); first %d: %s", n, min(n, 20), " | ".join(errors[:20]))
    title = (f"金蝶单据同步跳过 {first}" if n == 1 else f"金蝶单据同步跳过 {n} 张（如 {first}）")[:200]
    keepers = await users_with_role(db, "KEEPER")
    admins = await users_with_role(db, "ADMIN")
    for uid in dict.fromkeys(u.id for u in keepers + admins):
        await add_todo(db, uid, "SYNC_FAIL", title, "erpsync", 0, dedupe=True)


DOC_INSERT_BATCH = 500


def _prepare_new_doc(
    data: dict,
    *,
    source: str,
    materials_by_code: dict[str, Material],
    closed_periods: set[str],
    now: datetime,
) -> tuple[dict, list[dict], list[tuple[Material, object]]]:
    """内存中完成新建单据的全部业务校验并组装批量 INSERT 字典（逻辑与 erp.save_doc 完全一致）。"""
    no = (data.get("no") or "").strip()
    if not no:
        raise BizError("单据号必填")
    dtype = data.get("doc_type")
    if dtype not in erp.DOC_TYPES:
        raise BizError("单据类型不正确")
    ddate = date.fromisoformat(str(data.get("doc_date") or clock.today()))
    if source != "API_REF" and period_of(ddate) in closed_periods:
        raise BizError(f"{ddate:%Y-%m} 已关账，不能再录入该月单据")
    doc_status = (str(data.get("erp_doc_status") or "").strip().upper()) or ("C" if source != "API" else None)
    cancel_status = (str(data.get("erp_cancel_status") or "").strip().upper()) or ("A" if source != "API" else None)
    bill_type = (str(data.get("erp_bill_type") or data.get("bill_type") or "").strip()) or None
    raw_mod = data.get("erp_modified_at") if data.get("erp_modified_at") is not None else data.get("modified_at")
    erp_mod = _norm_dt(raw_mod)
    lines = data.get("lines") or []
    if not lines:
        raise BizError("单据至少一行")
    seen_line_nos: set[int] = set()
    line_dicts: list[dict] = []
    price_updates: list[tuple[Material, object]] = []
    for i, ln in enumerate(lines, start=1):
        line_no = int(ln.get("line_no") or i)
        if line_no in seen_line_nos:
            raise BizError(f"行号 {line_no} 重复")
        seen_line_nos.add(line_no)
        raw_code = str(ln.get("material_code") or "").strip()
        m = materials_by_code.get(raw_code)
        if m is None and raw_code:
            m = materials_by_code.get(raw_code.casefold())
        if not m:
            raise BizError(f"第 {line_no} 行物料编码不存在：{ln.get('material_code')}")
        q = D(ln.get("qty"))
        if q <= 0:
            raise BizError(f"第 {line_no} 行数量不正确")
        price = ln.get("unit_price")
        line_dicts.append({
            "line_no": line_no,
            "material_id": m.id,
            "qty": q,
            "project_code": ln.get("project_code"),
            "unit_price": D(price) if price not in (None, "") else None,
            "erp_entry_id": _int_opt(ln.get("erp_entry_id")),
            "src_bill_type": _str_opt(ln.get("src_bill_type")),
            "src_bill_no": _str_opt(ln.get("src_bill_no")),
            "src_entry_id": _int_opt(ln.get("src_entry_id")),
        })
        if price not in (None, "") and dtype in ("LL", "AB"):
            price_updates.append((m, price))
    doc_dict = {
        "no": no,
        "doc_type": dtype,
        "doc_date": ddate,
        "erp_doc_status": doc_status,
        "erp_cancel_status": cancel_status,
        "erp_bill_type": bill_type,
        "erp_modified_at": erp_mod,
        "remark": data.get("remark"),
        "received": False,
        "received_by": None,
        "received_at": None,
        "source": source,
        "created_by": None,
        "created_at": now,
    }
    return doc_dict, line_dicts, price_updates


async def _flush_new_docs(
    db: AsyncSession,
    pending: list[tuple[str, dict, list[dict], list[tuple[Material, object]], datetime | None]],
    stats: dict,
    ok_marks: list[datetime],
) -> None:
    """批量 multi-row INSERT 新单据头与明细行，避免上万张单据逐张 savepoint + flush。"""
    if not pending:
        return
    doc_dicts = [item[1] for item in pending]
    await db.execute(insert(ErpDoc), doc_dicts)
    batch_nos = [item[0] for item in pending]
    id_by_no = {
        str(no): int(did)
        for no, did in (
            await db.execute(select(ErpDoc.no, ErpDoc.id).where(ErpDoc.no.in_(batch_nos)))
        ).all()
    }
    all_lines: list[dict] = []
    price_dirty = False
    for no, _doc_dict, line_dicts, price_updates, mod_at in pending:
        did = id_by_no[no]
        for ln in line_dicts:
            ln["doc_id"] = did
            all_lines.append(ln)
        for m, price in price_updates:
            if m.unit_price is None or Decimal(str(m.unit_price)) != Decimal(str(price)):
                m.unit_price = price
                price_dirty = True
        stats["created"] += 1
        if mod_at:
            ok_marks.append(mod_at)
    for i in range(0, len(all_lines), 1000):
        await db.execute(insert(ErpLine), all_lines[i:i + 1000])
    if price_dirty:
        await db.flush()
    pending.clear()


async def _apply_docs(
    db: AsyncSession,
    rows: list[dict],
    *,
    notify_errors: bool = True,
    ref_backfill: bool = False,
    promote_api: bool = False,
) -> tuple[dict, list[datetime], list[datetime]]:
    """把金蝶单据写进单据镜像，返回 (统计, 成功单据的修改时间列表, 失败单据的修改时间列表)；单张失败不影响其他单据。
    预加载关账月份、物料字典与已有单据/明细，新单走批量 multi-row INSERT，旧单按需更新，大幅压缩大批量同步耗时。"""
    stats: dict = {"fetched": len(rows), "created": 0, "updated": 0, "unchanged": 0, "errors": []}
    ok_marks: list[datetime] = []
    fail_marks: list[datetime] = []
    if not rows:
        return stats, ok_marks, fail_marks

    win_start = _start_date_or_none() if ref_backfill else None
    now = clock.now()
    closed_periods = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}

    # 1. 批量预加载全部涉及的物料
    all_codes = sorted({
        str(ln.get("material_code") or "").strip()
        for row in rows
        for ln in (row.get("lines") or [])
    } - {""})
    materials_by_code: dict[str, Material] = {}
    for i in range(0, len(all_codes), 500):
        for m in (await db.scalars(select(Material).where(Material.code.in_(all_codes[i:i + 500])))).all():
            materials_by_code[m.code] = m
            materials_by_code.setdefault(m.code.casefold(), m)

    # 2. 批量预加载已存在的单据头、明细行与绑定标记
    all_nos = sorted({(row.get("no") or "").strip() for row in rows} - {""})
    existing_docs: dict[str, ErpDoc] = {}
    for i in range(0, len(all_nos), 500):
        for d in (
            await db.scalars(
                select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.no.in_(all_nos[i:i + 500]))
            )
        ).all():
            existing_docs[d.no] = d

    existing_lines_by_doc: dict[int, dict[int, ErpLine]] = {}
    bound_line_ids: set[int] = set()
    if existing_docs:
        exist_doc_ids = [d.id for d in existing_docs.values()]
        exist_line_ids: list[int] = []
        for i in range(0, len(exist_doc_ids), 500):
            for ln in (
                await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_(exist_doc_ids[i:i + 500])))
            ).all():
                existing_lines_by_doc.setdefault(ln.doc_id, {})[ln.line_no] = ln
                exist_line_ids.append(ln.id)
        for i in range(0, len(exist_line_ids), 500):
            bound_line_ids.update(
                int(elid)
                for elid in (
                    await db.scalars(
                        select(LedgerLine.erp_line_id)
                        .where(LedgerLine.erp_line_id.in_(exist_line_ids[i:i + 500]))
                        .distinct()
                    )
                ).all()
                if elid is not None
            )

    pending_new: list[tuple[str, dict, list[dict], list[tuple[Material, object]], datetime | None]] = []
    pending_nos: set[str] = set()

    for row in rows:
        no = (row.get("no") or "").strip()
        data = {**row, "no": no}
        if isinstance(data.get("doc_date"), (date, datetime)):
            data["doc_date"] = (data["doc_date"].date() if isinstance(data["doc_date"], datetime)
                                else data["doc_date"]).isoformat()

        # 若同一批输入里重复出现刚排队的单号，先落库该批再转为更新路径
        if no and no in pending_nos:
            await _flush_new_docs(db, pending_new, stats, ok_marks)
            pending_nos.clear()
            loaded = await db.scalar(select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.no == no))
            if loaded is not None:
                existing_docs[no] = loaded
                existing_lines_by_doc[loaded.id] = {
                    ln.line_no: ln for ln in (await db.scalars(select(ErpLine).where(ErpLine.doc_id == loaded.id))).all()
                }

        doc = existing_docs.get(no) if no else None
        if doc is None:
            doc_source = "API"
            if ref_backfill:
                ddate = _doc_date_of(data.get("doc_date"))
                if ddate and win_start and ddate < win_start:
                    doc_source = "API_REF"
            try:
                doc_dict, line_dicts, price_updates = _prepare_new_doc(
                    data,
                    source=doc_source,
                    materials_by_code=materials_by_code,
                    closed_periods=closed_periods,
                    now=now,
                )
            except BizError as e:
                stats["errors"].append(f"{no or '（无单号）'}：{e}")
                if row.get("modified_at"):
                    fail_marks.append(row["modified_at"])
                continue
            pending_new.append((no, doc_dict, line_dicts, price_updates, row.get("modified_at")))
            pending_nos.add(no)
            if len(pending_new) >= DOC_INSERT_BATCH:
                await _flush_new_docs(db, pending_new, stats, ok_marks)
                pending_nos.clear()
        else:
            try:
                changed = await _update(
                    db,
                    doc,
                    data,
                    ref_backfill=ref_backfill,
                    promote_api=promote_api,
                    materials_by_code=materials_by_code,
                    closed_periods=closed_periods,
                    existing_lines=existing_lines_by_doc.setdefault(doc.id, {}),
                    bound_line_ids=bound_line_ids,
                )
                if changed:
                    stats["updated"] += 1
                else:
                    stats["unchanged"] += 1
                if row.get("modified_at"):
                    ok_marks.append(row["modified_at"])
            except BizError as e:
                stats["errors"].append(f"{no or '（无单号）'}：{e}")
                if row.get("modified_at"):
                    fail_marks.append(row["modified_at"])

    if pending_new:
        await _flush_new_docs(db, pending_new, stats, ok_marks)
        pending_nos.clear()

    if notify_errors:
        await _notify_sync_errors(db, stats["errors"])
    return stats, ok_marks, fail_marks


async def apply_docs(db: AsyncSession, rows: list[dict]) -> dict:
    """把金蝶单据写进单据镜像，返回统计；单张失败不影响其他单据。"""
    return (await _apply_docs(db, rows))[0]


def _advance_watermark(jr: JobState, ok_marks: list[datetime], fail_marks: list[datetime], has_errors: bool) -> None:
    """安全推进增量水位：无错误时推到最大修改时间；部分失败时绝不越过最早的失败单据，避免失败单被增量永久跳过。"""
    old_mark: datetime | None = None
    if jr.last_key:
        try:
            old_mark = datetime.fromisoformat(jr.last_key)
        except ValueError:
            old_mark = None
    candidate: datetime | None = None
    if not has_errors:
        if ok_marks:
            candidate = max(ok_marks)
        elif old_mark is None:
            candidate = clock.now()
    elif ok_marks and fail_marks:
        earliest_fail = min(fail_marks)
        safe_ok = [m for m in ok_marks if m <= earliest_fail]
        if safe_ok:
            candidate = max(safe_ok)
    if candidate is not None and (old_mark is None or candidate > old_mark):
        jr.last_key = candidate.isoformat(timespec="seconds")


async def sync_docs(
    db: AsyncSession,
    full: bool = False,
    reader=None,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    date_field: str = "FModifyDate",
    doc_scope: str = "ALL",
    bill_nos: list[str] | str | None = None,
    all_types: bool = False,
) -> dict:
    """灵活同步金蝶单据（其他出库单 LL + 其他入库单 TL + 历史源单按单补拉）、自动补齐缺失物料、写入镜像、自动生成领用行：
    1. bill_nos 非空：按指定单个或多个单据号同步（自动识别出库/入库，不限单据类型、审核状态与时间范围）；
    2. date_from / date_to 非空：按指定时间范围同步（支持 FDate 单据日期或 FModifyDate 修改日期，默认拉全部单据类型）；
    3. 默认模式：增量同步（按各自水位回退 10 分钟），首次同步或 full=True 时默认从最近上个月（上个月 1 日）起同步。"""
    scope = (doc_scope or "ALL").strip().upper()
    if scope not in ("ALL", "OUT", "IN"):
        raise BizError(f"同步范围不正确：{doc_scope}，可选 ALL / OUT / IN")
    clean_nos = _parse_bill_nos(bill_nos)
    if date_from and date_to and date_from > date_to:
        raise BizError("同步起始日期不能晚于结束日期")
    field = "FDate" if (date_field or "").strip() == "FDate" else "FModifyDate"

    # ---- 模式 A：按单据号批量同步 ----
    if clean_nos:
        own = reader is None
        reader = reader or make_reader()
        rows_out: list[dict] = []
        rows_in: list[dict] = []
        rows_ref_out: list[dict] = []
        try:
            fetch_batch = getattr(reader, "fetch_docs_by_bill_nos", None)
            if callable(fetch_batch):
                rows_out, rows_in = await _call_reader(fetch_batch, clean_nos, doc_scope=scope)
            else:
                fetch_doc_fn = getattr(reader, "fetch_doc", None)
                if not callable(fetch_doc_fn):
                    raise BizError("当前金蝶读取器不支持按单据号同步")
                for no in clean_nos:
                    have = await db.scalar(select(ErpDoc).where(ErpDoc.no == no))
                    hint = have.doc_type if have else ""
                    row = await _maybe(fetch_doc_fn(no, hint))
                    if row is None:
                        continue
                    rtype = (row.get("doc_type") or hint or ("LL" if no.upper().startswith("QTCK") else "TL")).upper()
                    row_norm = {**row, "no": no, "doc_type": rtype}
                    if rtype == "TL":
                        if scope in ("ALL", "IN"):
                            rows_in.append(row_norm)
                    elif scope in ("ALL", "OUT"):
                        rows_out.append(row_norm)

            fetch_by_nos = getattr(reader, "fetch_docs_by_nos", None)
            if callable(fetch_by_nos) and rows_in:
                known_ll_nos = set(
                    (await db.scalars(select(ErpDoc.no).where(ErpDoc.doc_type.in_(("LL", "AB"))))).all()
                )
                known_ll_nos.update(str(r.get("no") or "").strip() for r in rows_out if r.get("no"))
                missing_src = sorted({
                    str(ln.get("src_bill_no") or "").strip()
                    for r in rows_in
                    for ln in (r.get("lines") or [])
                    if str(ln.get("src_bill_type") or "").strip() == MIS_OUT and str(ln.get("src_bill_no") or "").strip()
                } - known_ll_nos)
                if missing_src:
                    rows_ref_out = await _maybe(fetch_by_nos(missing_src, rd_only=False))
            mat_backfill = await _ensure_materials(db, [*rows_out, *rows_ref_out, *rows_in], reader)
        finally:
            if own and hasattr(reader, "close"):
                await _maybe(reader.close())

        stats_out, _, _ = await _apply_docs(db, rows_out, notify_errors=False, promote_api=True)
        if rows_ref_out:
            stats_ref, _, _ = await _apply_docs(db, rows_ref_out, notify_errors=False, ref_backfill=True)
        else:
            stats_ref = {"fetched": 0, "created": 0, "updated": 0, "unchanged": 0, "errors": []}
        stats_in, _, _ = await _apply_docs(db, rows_in, notify_errors=False, promote_api=True)
        found_nos = {str(r.get("no") or "").strip() for r in [*rows_out, *rows_in] if r.get("no")}
        not_found = [n for n in clean_nos if n not in found_nos]
        errors = [*stats_out["errors"], *stats_ref["errors"], *stats_in["errors"]]
        for nf in not_found:
            errors.append(f"{nf}：金蝶里查不到该单据（库存组织 {settings.k3_use_org or '不限'}）")
        auto_bound = await erp.auto_bind(db)
        return {
            "fetched": stats_out["fetched"] + stats_ref["fetched"] + stats_in["fetched"],
            "created": stats_out["created"] + stats_ref["created"] + stats_in["created"],
            "updated": stats_out["updated"] + stats_ref["updated"] + stats_in["updated"],
            "unchanged": stats_out["unchanged"] + stats_ref["unchanged"] + stats_in["unchanged"],
            "errors": errors,
            "error_count": len(errors),
            "auto_bound": auto_bound,
            "materials_created": mat_backfill["created"],
            "mode": "bill_nos",
            "doc_scope": scope,
            "requested_nos": clean_nos,
            "synced_nos": [n for n in clean_nos if n in found_nos],
            "not_found": not_found,
            "out_fetched": stats_out["fetched"],
            "out_created": stats_out["created"],
            "out_updated": stats_out["updated"],
            "ref_out_fetched": stats_ref["fetched"],
            "ref_out_created": stats_ref["created"],
            "ref_out_updated": stats_ref["updated"],
            "in_fetched": stats_in["fetched"],
            "in_created": stats_in["created"],
            "in_updated": stats_in["updated"],
        }

    # ---- 模式 B：按自定义时间范围同步 ----
    is_range = date_from is not None or date_to is not None
    if is_range:
        since = datetime.combine(date_from, datetime.min.time()) if date_from else start_since()
        until = datetime.combine(date_to, datetime.max.time().replace(microsecond=0)) if date_to else None
        own = reader is None
        reader = reader or make_reader()
        fetch_in_with_src = getattr(reader, "fetch_in_docs_with_sources", None)
        fetch_in = getattr(reader, "fetch_in_docs", None)
        fetch_by_nos = getattr(reader, "fetch_docs_by_nos", None)
        has_in = callable(fetch_in_with_src) or callable(fetch_in)
        rows_out = []
        rows_in = []
        rows_ref_out = []
        try:
            if scope in ("ALL", "OUT"):
                rows_out = await _call_reader(
                    reader.fetch_docs,
                    since,
                    until=until,
                    date_field=field,
                    all_types=all_types,
                )
            if scope in ("ALL", "IN") and has_in:
                known_ll_nos = set(
                    (await db.scalars(select(ErpDoc.no).where(ErpDoc.doc_type.in_(("LL", "AB"))))).all()
                )
                known_ll_nos.update(str(r.get("no") or "").strip() for r in rows_out if r.get("no"))
                if callable(fetch_in_with_src):
                    rows_in, rows_ref_out = await _call_reader(
                        fetch_in_with_src,
                        since,
                        until=until,
                        date_field=field,
                        known_ll_nos=known_ll_nos,
                        all_types=all_types,
                    )
                else:
                    rows_in = await _call_reader(
                        fetch_in,
                        since,
                        until=until,
                        date_field=field,
                        known_ll_nos=known_ll_nos,
                        all_types=all_types,
                    )
                    if callable(fetch_by_nos) and rows_in:
                        missing_src = sorted({
                            str(ln.get("src_bill_no") or "").strip()
                            for r in rows_in
                            for ln in (r.get("lines") or [])
                            if str(ln.get("src_bill_type") or "").strip() == MIS_OUT and str(ln.get("src_bill_no") or "").strip()
                        } - known_ll_nos)
                        if missing_src:
                            rows_ref_out = await _maybe(fetch_by_nos(missing_src, rd_only=False if all_types else settings.k3_in_only_linked_ll))
            mat_backfill = await _ensure_materials(db, [*rows_out, *rows_ref_out, *rows_in], reader)
        finally:
            if own and hasattr(reader, "close"):
                await _maybe(reader.close())

        stats_out, _, _ = await _apply_docs(db, rows_out, notify_errors=False, promote_api=True)
        if rows_ref_out:
            stats_ref, _, _ = await _apply_docs(db, rows_ref_out, notify_errors=False, ref_backfill=True)
        else:
            stats_ref = {"fetched": 0, "created": 0, "updated": 0, "unchanged": 0, "errors": []}
        stats_in, _, _ = await _apply_docs(db, rows_in, notify_errors=False, promote_api=True)
        errors = [*stats_out["errors"], *stats_ref["errors"], *stats_in["errors"]]
        await _notify_sync_errors(db, errors)
        auto_bound = await erp.auto_bind(db)
        return {
            "fetched": stats_out["fetched"] + stats_ref["fetched"] + stats_in["fetched"],
            "created": stats_out["created"] + stats_ref["created"] + stats_in["created"],
            "updated": stats_out["updated"] + stats_ref["updated"] + stats_in["updated"],
            "unchanged": stats_out["unchanged"] + stats_ref["unchanged"] + stats_in["unchanged"],
            "errors": errors,
            "error_count": len(errors),
            "auto_bound": auto_bound,
            "materials_created": mat_backfill["created"],
            "mode": "range",
            "doc_scope": scope,
            "date_field": field,
            "date_from": since.date().isoformat(),
            "date_to": until.date().isoformat() if until else None,
            "since": since.isoformat(sep=" ", timespec="seconds"),
            "until": until.isoformat(sep=" ", timespec="seconds") if until else None,
            "out_fetched": stats_out["fetched"],
            "out_created": stats_out["created"],
            "out_updated": stats_out["updated"],
            "ref_out_fetched": stats_ref["fetched"],
            "ref_out_created": stats_ref["created"],
            "ref_out_updated": stats_ref["updated"],
            "in_fetched": stats_in["fetched"],
            "in_created": stats_in["created"],
            "in_updated": stats_in["updated"],
        }

    # ---- 模式 C：默认增量 / 全量同步 ----
    jr = await _job(db, JOB)
    incremental, since = _resolve_since(jr, full)
    own = reader is None
    reader = reader or make_reader()
    fetch_in_with_src = getattr(reader, "fetch_in_docs_with_sources", None)
    fetch_in = getattr(reader, "fetch_in_docs", None)
    fetch_by_nos = getattr(reader, "fetch_docs_by_nos", None)
    has_in = (callable(fetch_in_with_src) or callable(fetch_in)) and scope in ("ALL", "IN")
    jr_in = await _job(db, JOB_IN) if has_in else None
    inc_in, since_in = False, None
    rows_out = []
    rows_in = []
    rows_ref_out = []
    try:
        if jr_in is not None:
            inc_in, since_in = _resolve_since(jr_in, full)
        if scope in ("ALL", "OUT"):
            rows_out = await _call_reader(reader.fetch_docs, since, all_types=all_types)
        if has_in:
            known_ll_nos = set(
                (await db.scalars(select(ErpDoc.no).where(ErpDoc.doc_type.in_(("LL", "AB"))))).all()
            )
            known_ll_nos.update(str(r.get("no") or "").strip() for r in rows_out if r.get("no"))
            if callable(fetch_in_with_src):
                rows_in, rows_ref_out = await _call_reader(
                    fetch_in_with_src, since_in, known_ll_nos=known_ll_nos, all_types=all_types
                )
            else:
                rows_in = await _call_reader(
                    fetch_in, since_in, known_ll_nos=known_ll_nos, all_types=all_types
                )
                if callable(fetch_by_nos) and rows_in:
                    missing_src = sorted({
                        str(ln.get("src_bill_no") or "").strip()
                        for r in rows_in
                        for ln in (r.get("lines") or [])
                        if str(ln.get("src_bill_type") or "").strip() == MIS_OUT and str(ln.get("src_bill_no") or "").strip()
                    } - known_ll_nos)
                    if missing_src:
                        rows_ref_out = await _maybe(
                            fetch_by_nos(missing_src, rd_only=False if all_types else settings.k3_in_only_linked_ll)
                        )
        mat_backfill = await _ensure_materials(db, [*rows_out, *rows_ref_out, *rows_in], reader)
    finally:
        if own and hasattr(reader, "close"):
            await _maybe(reader.close())
    stats_out, ok_out, fail_out = await _apply_docs(db, rows_out, notify_errors=False)
    if rows_ref_out:
        stats_ref, _, _ = await _apply_docs(db, rows_ref_out, notify_errors=False, ref_backfill=True)
    else:
        stats_ref = {"fetched": 0, "created": 0, "updated": 0, "unchanged": 0, "errors": []}
    if has_in:
        stats_in, ok_in, fail_in = await _apply_docs(db, rows_in, notify_errors=False)
    else:
        stats_in, ok_in, fail_in = {"fetched": 0, "created": 0, "updated": 0, "unchanged": 0, "errors": []}, [], []
    errors = [*stats_out["errors"], *stats_ref["errors"], *stats_in["errors"]]
    await _notify_sync_errors(db, errors)

    auto_bound = await erp.auto_bind(db)
    now = clock.now()
    if scope in ("ALL", "OUT"):
        _advance_watermark(jr, ok_out, fail_out, bool(stats_out["errors"]))
    if jr_in is not None:
        _advance_watermark(jr_in, ok_in, fail_in, bool(stats_in["errors"]))

    stats: dict = {
        "fetched": stats_out["fetched"] + stats_ref["fetched"] + stats_in["fetched"],
        "created": stats_out["created"] + stats_ref["created"] + stats_in["created"],
        "updated": stats_out["updated"] + stats_ref["updated"] + stats_in["updated"],
        "unchanged": stats_out["unchanged"] + stats_ref["unchanged"] + stats_in["unchanged"],
        "errors": errors,
        "auto_bound": auto_bound,
        "materials_created": mat_backfill["created"],
        "mode": "incremental" if incremental else "full",
        "since": since.isoformat(sep=" ", timespec="seconds"),
        "error_count": len(errors),
        "out_fetched": stats_out["fetched"],
        "out_created": stats_out["created"],
        "out_updated": stats_out["updated"],
        "ref_out_fetched": stats_ref["fetched"],
        "ref_out_created": stats_ref["created"],
        "ref_out_updated": stats_ref["updated"],
        "in_fetched": stats_in["fetched"],
        "in_created": stats_in["created"],
        "in_updated": stats_in["updated"],
    }
    if jr_in is not None and since_in is not None:
        stats["in_mode"] = "incremental" if inc_in else "full"
        stats["in_since"] = since_in.isoformat(sep=" ", timespec="seconds")

    if scope in ("ALL", "OUT"):
        jr.last_run_at = now
        # 落库只存汇总计数，不存错误明细列表（避免大批量报错撑爆 TEXT 字段；错误明细已记入日志）
        summary = {k: v for k, v in stats.items() if k != "errors"}
        jr.last_result = json.dumps(summary, ensure_ascii=False)
        await put_job(db, jr)

    if jr_in is not None and since_in is not None:
        jr_in.last_run_at = now
        summary_in = {
            "fetched": stats_in["fetched"],
            "created": stats_in["created"],
            "updated": stats_in["updated"],
            "unchanged": stats_in["unchanged"],
            "error_count": len(stats_in["errors"]),
            "mode": "incremental" if inc_in else "full",
            "since": since_in.isoformat(sep=" ", timespec="seconds"),
        }
        jr_in.last_result = json.dumps(summary_in, ensure_ascii=False)
        await put_job(db, jr_in)

    return stats


async def fetch_one(db: AsyncSession, bill_no: str, doc_type: str = "", reader=None) -> ErpDoc:
    """按单号从金蝶取一张单据写进单据镜像（支持其他出库单 LL / A 转 B 单 AB / 退库单 TL，默认自动识别单据类型）。
    中台已有这张单就按金蝶最新内容更新（并将源单补拉 API_REF 晋升为 API）；若引用了本地缺失的物料或源单会自动补齐。"""
    req_type = (doc_type or "").strip().upper()
    if req_type == "AUTO":
        req_type = ""
    if req_type and req_type not in erp.DOC_TYPES:
        raise BizError(f"单据类型不正确：{doc_type}，可选 LL / AB / TL 或留空自动识别")
    no = (bill_no or "").strip()
    if not no:
        raise BizError("请输入金蝶单号")
    have = await db.scalar(select(ErpDoc).where(ErpDoc.no == no))
    # 若显式指定了类型且与本地已登记类型冲突，仅在调用方强指定不同类型时校验；默认留空自动识别时直接按已有/金蝶实际类型更新
    if req_type and have is not None and have.doc_type != req_type:
        raise BizError(f"单据 {no} 在中台已登记为 {have.doc_type} 类型，请选择自动识别或核对类型")
    query_type = req_type or (have.doc_type if have is not None else "")
    own = reader is None
    reader = reader or make_reader()
    ref_rows: list[dict] = []
    try:
        row = await _maybe(reader.fetch_doc(no, query_type))
        if row is not None and row.get("lines"):
            fetch_by_nos = getattr(reader, "fetch_docs_by_nos", None)
            if callable(fetch_by_nos):
                src_nos = sorted({
                    str(ln.get("src_bill_no") or "").strip()
                    for ln in (row.get("lines") or [])
                    if str(ln.get("src_bill_type") or "").strip() == MIS_OUT and str(ln.get("src_bill_no") or "").strip()
                })
                if src_nos:
                    existing_src = set((await db.scalars(select(ErpDoc.no).where(ErpDoc.no.in_(src_nos)))).all())
                    missing_src = [n for n in src_nos if n not in existing_src]
                    if missing_src:
                        ref_rows = await _maybe(fetch_by_nos(missing_src, rd_only=False))
            await _ensure_materials(db, [row, *ref_rows], reader)
    finally:
        if own and hasattr(reader, "close"):
            await _maybe(reader.close())
    if row is None:
        raise BizError(f"金蝶里查不到单据 {no}（库存组织 {settings.k3_use_org or '不限'}）")
    if not row.get("lines"):
        raise BizError(f"金蝶单据 {no} 没有明细")
    if ref_rows:
        await _apply_docs(db, ref_rows, notify_errors=False, ref_backfill=True)
    resolved_type = (
        have.doc_type
        if have is not None
        else (req_type or str(row.get("doc_type") or "").strip().upper() or ("LL" if no.upper().startswith("QTCK") else "TL"))
    )
    data = {**row, "no": no, "doc_type": resolved_type}
    if isinstance(data.get("doc_date"), (date, datetime)):
        data["doc_date"] = (data["doc_date"].date() if isinstance(data["doc_date"], datetime)
                            else data["doc_date"]).isoformat()
    if have is None:
        doc = await erp.save_doc(db, None, data, source="API")
    else:
        await _update(db, have, data, promote_api=True)
        doc = have
    if doc.doc_type in ("LL", "AB"):
        await erp.auto_bind(db)
    return doc


async def quarter_sync(db: AsyncSession) -> dict | None:
    """每 15 分钟的巡检调用：没配置金蝶就跳过；网页上关闭了自动同步、或距上次同步不满设定间隔时跳过；
    单据表单还没接入时跳过且不报警；缺失物料自动按编码补齐；其他失败通知管理员，不影响其他任务。"""
    if not settings.k3_enabled:
        return None
    if not await auto_due(db):
        return {"skipped": "未到自动同步时间或已关闭自动同步"}
    try:
        if db.in_nested_transaction():
            async with db.begin_nested():
                return await sync_docs(db)
        return await sync_docs(db)
    except NotImplementedError as e:
        return {"skipped": str(e)[:200]}
    except Exception as e:  # noqa: BLE001  接口失败只记录，不中断巡检
        log.exception("doc sync failed")
        if not db.in_nested_transaction():
            await db.rollback()
        for a in await users_with_role(db, "ADMIN"):
            await add_todo(db, a.id, "SYNC_FAIL", f"金蝶单据同步失败：{str(e)[:180]}", "job", 1, dedupe=True)
        return {"error": str(e)[:200]}

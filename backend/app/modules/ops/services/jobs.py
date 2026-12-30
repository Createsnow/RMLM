"""定时任务。调度器每 15 分钟调用一次 tick()，按日/周/季/月的周期键判断是否需要执行。

不依赖 Redis：多实例部署时用 MySQL GET_LOCK 保证同一时刻只有一个实例在跑。
"""
import inspect
import logging
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core import clock
from ....db.models import LedgerLine, Project, Requisition, Todo, User
from ....platform import wecom
from ....platform.common import (
    add_todo,
    add_todos_bulk,
    close_todo,
    get_job,
    kv_get,
    kv_set,
    notify,
    period_of,
    quarter_of,
    save_job,
    users_with_role,
)
from ....platform.hooks import emit_assignment_changed
from ....platform.locks import try_mysql_lock
from ....platform.policies.approval import ApprovalRoster
from ....platform.policies.eligibility import eligible_ids
from ...disposal import api as disposal
from ...erp import api as erp
from ...ledger import api as ledger
from ...master import api as master_sync
from ...recon import api as recon
from ...requisition import api as requisition
from . import todo_sweep

log = logging.getLogger("rmlm.jobs")


# ------------------------------------------------------------------ 单步隔离
# 每一步在自己的保存点里执行：某一步出错只回滚这一步、给管理员派待办，其余步骤和每日 / 每周等执行标记照常
# （原来任何一步抛错，整次巡检全部回滚，连"今天已跑过"的标记也回滚，某一步持续出错时每日任务永远跑不成）。
STEPS = {
    "push": "企微推送补发", "doc_sync": "拉取金蝶单据", "auto_bound": "自动生成领用行", "approve": "审核提醒与升级",
    "unbound": "ERP 有单无明细", "sweep": "关闭已办完的待办", "escalate_todo": "待办升级", "locked": "结存异常锁行",
    "recon_card": "对账差异消息卡推送",
    "card_policy": "消息卡策略定时推送",
    "recon": "每日对账", "material_sync": "金蝶物料同步", "contact_sync": "企微通讯录同步", "lab": "D02 实验结论预警",
    "overdue": "超期与冻结", "lapsed": "长周期季度确认过期", "weekly": "报废批次", "quarterly": "季度任务",
    "monthly": "关账提醒",
    "retire_recon": "关闭未纳入正式对账的历史待办", "retire_unbound": "清理失效的漏绑提醒",
    "assignments": "核对在岗责任人与有效代理",
}


async def _step(db: AsyncSession, key: str, fn, *args):
    """按步骤隔离并独立提交事务：每完成一步立刻 commit 可见，避免长事务快照阻塞与整轮回滚。"""
    nested = db.in_nested_transaction()
    try:
        if nested:
            async with db.begin_nested():
                res = fn(db, *args)
                return await res if inspect.isawaitable(res) else res
        res = fn(db, *args)
        out = await res if inspect.isawaitable(res) else res
        await db.commit()
        return out
    except Exception as e:  # noqa: BLE001  单步失败不影响其他步骤
        log.exception("job step %s failed", key)
        if not nested:
            await db.rollback()
        msg = f"定时任务「{STEPS.get(key, key)}」出错：{str(e)[:150]}"
        for a in await users_with_role(db, "ADMIN"):
            await add_todo(db, a.id, "JOB_FAIL", msg, "jobstep", list(STEPS).index(key) if key in STEPS else 0, dedupe=True)
        if not nested:
            await db.commit()
        return {"error": str(e)[:200]}


# ------------------------------------------------------------------ 每 15 分钟
async def _approvals(db: AsyncSession) -> dict:
    """审核：4 小时提醒，24 小时升级上一级。"""
    now = clock.now()
    out = {"remind": 0, "escalate": 0}
    roster = await ApprovalRoster.load(db)
    for req in (await db.scalars(select(Requisition).where(Requisition.status == "PENDING"))).all():
        age = now - req.created_at
        if age < timedelta(hours=4) or req.escalation == 2:
            continue
        plan = requisition.review_plan(roster, req, escalate=age >= timedelta(hours=24))
        if req.escalation == 0 and plan.primary is not None:
            req.escalation = 1
            for uid in plan.targets:
                await notify(db, uid, f"领料申请 {req.no} 已超过 4 小时未审核，请尽快处理", "req", req.id)
            out["remind"] += 1
        if age >= timedelta(hours=24) and req.escalation < 2:
            up = plan.escalated_to
            if up:
                req.escalation = 2
                req.escalated_to_id = up
                await add_todo(db, up, "APPROVE", f"【升级】领料申请 {req.no} 超 24 小时未审核", "req", req.id, level=2)
                out["escalate"] += 1
    await db.flush()
    return out


async def _unbound(db: AsyncSession) -> int:
    """仅对有业务线索、已审核且未作废、超过 24 小时仍未配单的出库行提醒补登。"""
    keepers = await ledger.duty_users(db, "KEEPER", "issue:view")
    if not keepers:
        return 0
    rows = await todo_sweep.unbound_alert_rows(db)
    if not rows:
        return 0
    open_pairs = {
        (int(uid), int(rid))
        for uid, rid in (
            await db.execute(
                select(Todo.user_id, Todo.ref_id).where(
                    Todo.kind == "ERP_UNBOUND",
                    Todo.level == 1,
                    Todo.ref_type == "erpline",
                    Todo.state == "OPEN",
                    Todo.ref_id.is_not(None),
                )
            )
        ).all()
    }
    todos_to_add: list[dict] = []
    for ln_id, line_no, doc_no in rows:
        title = f"ERP 有单无明细：{doc_no} 第 {line_no} 行，请补登"
        for k in keepers:
            if (k.id, int(ln_id)) in open_pairs:
                continue
            todos_to_add.append({
                "user_id": k.id,
                "kind": "ERP_UNBOUND",
                "title": title,
                "ref_type": "erpline",
                "ref_id": int(ln_id),
            })
            open_pairs.add((k.id, int(ln_id)))
    n = await add_todos_bulk(db, todos_to_add)
    await db.flush()
    return n


async def _escalate_todos(db: AsyncSession) -> dict:
    """通用升级：48 小时未处理 → 直属上级；连续 3 天未关闭 → 月度经营会挂账。"""
    now = clock.now()
    out = {"todo_l2": 0, "todo_l3": 0}
    cutoff_l2 = now - timedelta(hours=48)
    cutoff_l3 = now - timedelta(days=3)
    due_todos = list(
        (
            await db.scalars(
                select(Todo).where(
                    Todo.state == "OPEN",
                    Todo.is_notice.is_(False),
                    Todo.level == 1,
                    Todo.kind != "APPROVE",
                    Todo.escalated < 2,
                    Todo.created_at <= cutoff_l2,
                )
            )
        ).all()
    )
    if not due_todos:
        return out
    users_by_id = {u.id: u for u in (await db.scalars(select(User))).all()}
    approvers = await users_with_role(db, "APPROVER")
    esc_targets = approvers or await users_with_role(db, "ADMIN")
    eligible = await eligible_ids(db)
    bulk_todos: list[dict] = []
    for t in due_todos:
        if t.created_at <= cutoff_l2 and t.escalated == 0:
            owner = users_by_id.get(t.user_id)
            mgr = owner.manager_id if owner and owner.manager_id in eligible else next(
                (u.id for u in esc_targets if u.id != t.user_id), None)
            if mgr:
                # 48 小时只督办，绝不因升级生成签收、财务复核等操作授权。
                # 按原事件类型保留消息开关和办结联动，个人待办数只统计一级责任人。
                t.escalated = 1
                bulk_todos.append({
                    "user_id": mgr,
                    "kind": t.kind,
                    "title": f"【二级】{owner.name if owner else t.user_id}：{t.title}"[:255],
                    "notice": True,
                    "ref_type": t.ref_type,
                    "ref_id": t.ref_id,
                    "level": 2,
                    "parent_id": t.id,
                })
                out["todo_l2"] += 1
        if t.created_at <= cutoff_l3 and t.escalated < 2:
            t.escalated = 2
            for mgr in esc_targets:
                bulk_todos.append({
                    "user_id": mgr.id,
                    "kind": "NOTICE",
                    "title": f"【三级挂账】{t.title}"[:255],
                    "ref_type": t.ref_type,
                    "ref_id": t.ref_id,
                    "notice": True,
                    "parent_id": t.id,
                })
            out["todo_l3"] += 1
    if bulk_todos:
        await add_todos_bulk(db, bulk_todos)
    await db.flush()
    return out


async def _lock_abnormal(db: AsyncSession) -> int:
    """结存异常锁行。"""
    n = 0
    lines = list((await db.scalars(select(LedgerLine).where(LedgerLine.locked.is_(False), LedgerLine.voided.is_(False)))).all())
    calcs = await ledger.load(db, lines)
    for line in lines:
        c = calcs[line.id]
        if c.balance < 0 or c.balance > line.qty:
            line.locked, line.lock_reason = True, f"结存异常（{c.balance}）"
            for a in await users_with_role(db, "ADMIN"):
                await add_todo(db, a.id, "LOCKED_LINE", f"结存异常已锁行：{line.code}，48 小时内修正", "line", line.id,
                               due_hours=48)
            n += 1
    await db.flush()
    return n


async def quarter_hour(db: AsyncSession, *, run_recon_card: bool = True) -> dict:
    stats: dict = {
        # 先取消旧范围的待办及待发卡片，避免升级后第一次巡检先补发再销项。
        "retire_recon": await _step(db, "retire_recon", recon.retire_unmanaged_todos),
        "retire_unbound": await _step(db, "retire_unbound", todo_sweep.sweep_unbound, True),
        "assignments": await _step(db, "assignments", emit_assignment_changed),
        "push": await _step(db, "push", wecom.retry_pending),
        # 拉金蝶单据；按申请号自动生成领用行（含申请晚于单据审核通过的情况）
        "doc_sync": await _step(db, "doc_sync", erp.quarter_sync),
        "auto_bound": await _step(db, "auto_bound", erp.auto_bind),
    }
    # 定时同步内部也会尝试配单。任一路径新建了绑定，就在本轮推送前刷新正式范围。
    sync = stats["doc_sync"] or {}
    if sync.get("auto_bound") or (isinstance(stats["auto_bound"], int) and stats["auto_bound"] > 0):
        stats["recon"] = await _step(db, "recon", recon.run)
    appr = await _step(db, "approve", _approvals)
    stats.update(appr if "error" not in appr else {"remind": appr, "escalate": appr})
    stats["unbound"] = await _step(db, "unbound", _unbound)
    # 升级之前先关掉已经办完的处置类待办（行已清零、归还日已延后、事件已冲销、单据已反审核……），免得误升级
    stats["sweep"] = await _step(db, "sweep", todo_sweep.sweep)
    esc = await _step(db, "escalate_todo", _escalate_todos)
    stats.update(esc if "error" not in esc else {"todo_l2": esc, "todo_l3": esc})
    stats["locked"] = await _step(db, "locked", _lock_abnormal)
    if run_recon_card:
        stats["recon_card"] = await _step(db, "recon_card", wecom.run_recon_card_jobs)
        stats["card_policy"] = await _step(db, "card_policy", wecom.run_card_policy_jobs)
    await db.flush()
    return stats


# ------------------------------------------------------------------ 每天
async def _lab(db: AsyncSession) -> int:
    """D02 可靠性实验：送实验室超过 30 天未回填结论 → 预警待办（48 小时未处理按通用规则升级直属上级）。"""
    LAB_CONCLUSION_DAYS, lab_pending = ledger.LAB_CONCLUSION_DAYS, ledger.lab_pending

    now, n = clock.now(), 0
    for e in await lab_pending(db):
        if e.created_at < now - timedelta(days=LAB_CONCLUSION_DAYS):
            line = await db.get(LedgerLine, e.line_id)
            if not line or line.voided:
                continue
            if await add_todo(db, line.holder_id, "LAB_CONCLUSION",
                              f"{line.code} 送可靠性实验已超 {LAB_CONCLUSION_DAYS} 天未回填结论，请补填", "line", line.id,
                              dedupe=True):
                n += 1
    await db.flush()
    return n


async def _overdue(db: AsyncSession) -> dict:
    """超期待办与冻结、长周期到期提醒、项目结项检查。"""
    now, today = clock.now(), clock.today()
    out = {"overdue": 0, "frozen": 0, "renew": 0, "project": 0}
    eligible = await eligible_ids(db)
    reviewers = {u.id for u in await users_with_role(db, "APPROVER")}
    admins = {u.id for u in await users_with_role(db, "ADMIN")}
    lines = list((await db.scalars(select(LedgerLine).where(LedgerLine.signed.is_(True), LedgerLine.voided.is_(False)))).all())
    calcs = await ledger.load(db, lines)
    for line in lines:
        c = calcs[line.id]
        if c.balance <= 0:
            continue
        if ledger.is_overdue(line, c, today):
            await add_todo(db, line.holder_id, "OVERDUE", f"{line.code} 已超过预计归还日，请退库、报废或申请改归还日",
                           "line", line.id, dedupe=True)
            out["overdue"] += 1
            standard = (not line.long_cycle) or line.long_cycle_lapsed
            idle_since = c.last_action_at or line.created_at
            holder = await db.get(User, line.holder_id)
            recently_released = bool(holder.unfrozen_at and holder.unfrozen_at > now - timedelta(days=14))
            # 最上级（没有直属上级的人，如顶层管理员）不冻结：冻结后没人能解冻（业务确认 2026-11-25）
            if (standard and holder.manager_id and not holder.frozen and not recently_released
                    and (today - line.due_date).days > 14 and idle_since < now - timedelta(days=14)):
                holder.frozen = True
                holder.frozen_at = now
                holder.freeze_reason = f"{line.code} 超期连续 2 周无动作"
                await notify(db, holder.id, f"因 {line.code} 超期连续 2 周无动作，您的新领用已被冻结", "line", line.id)
                targets = ({holder.manager_id} if holder.manager_id in eligible else
                           (reviewers - {holder.id}) or (admins - {holder.id}))
                for uid in sorted(targets):
                    await add_todo(db, uid, "UNFREEZE", f"{holder.name} 已被冻结新领用，请处理后解冻",
                                   "user", holder.id, dedupe=True)
                out["frozen"] += 1
        if line.long_cycle and line.long_cycle_max and (line.long_cycle_max - today).days <= 30:
            if await add_todo(db, line.holder_id, "RENEW_REMIND",
                              f"长周期物料 {line.code} 将于 {line.long_cycle_max} 到达最长期限，请续期或处置",
                              "line", line.id, dedupe=True):
                out["renew"] += 1
        project = await db.get(Project, line.project_id)
        if project.closed:
            if await add_todo(db, line.holder_id, "PROJECT_CLOSED", f"项目 {project.code} 已结项，{line.code} 须清零",
                              "line", line.id, dedupe=True):
                out["project"] += 1
    await db.flush()
    return out


async def _lapsed(db: AsyncSession) -> int:
    """长周期季度确认：季末 7 天内未确认 → 按标准类处理。"""
    now, n = clock.now(), 0
    for t in (await db.scalars(select(Todo).where(Todo.kind == "QCONFIRM", Todo.state == "OPEN", Todo.due_at < now))).all():
        line = await db.get(LedgerLine, t.ref_id)
        if line and (await ledger.load_one(db, line)).balance <= 0:
            # 待确认期间已用完 / 退库：无需再确认，关掉待办，也不按标准类处理
            await close_todo(db, t, now)
            continue
        if line and not line.long_cycle_lapsed:
            line.long_cycle_lapsed = True
            await notify(db, line.holder_id, f"{line.code} 未按期做季度在用确认，已按标准类超期规则处理", "line", line.id)
            n += 1
    await db.flush()
    return n


_UNSET = object()


async def daily(db: AsyncSession, *, material_sync_res=_UNSET) -> dict:
    stats: dict = {
        "recon": await _step(db, "recon", recon.run),
        "material_sync": (await _step(db, "material_sync", master_sync.daily_sync)
                          if material_sync_res is _UNSET else material_sync_res),
        "contact_sync": await _step(db, "contact_sync", wecom.daily_sync),
        "lab": await _step(db, "lab", _lab),
    }
    od = await _step(db, "overdue", _overdue)
    stats.update(od if "error" not in od else {"overdue": od})
    stats["lapsed"] = await _step(db, "lapsed", _lapsed)
    await db.flush()
    return stats


async def weekly(db: AsyncSession) -> dict:
    """退库与报废已统一走退库单（其他入库单）实时核销，不再生成报废周批次。"""
    return {"batches": 0}


async def quarterly(db: AsyncSession) -> dict:
    """新季度第一天：发起长周期在用确认（7 天内完成）；记录季初超期快照。"""
    q = quarter_of(clock.today())
    lines = list((await db.scalars(select(LedgerLine).where(LedgerLine.signed.is_(True), LedgerLine.voided.is_(False)))).all())
    calcs = await ledger.load(db, lines)
    n = 0
    overdue_ids: set[int] = set(await kv_get(db, f"snapshot:overdue:{q}") or [])
    for line in lines:
        c = calcs[line.id]
        if c.balance <= 0:
            continue
        if line.long_cycle:
            await add_todo(db, line.holder_id, "QCONFIRM", f"长周期物料季度在用确认：{line.code}", "line", line.id,
                           due_at=clock.now() + timedelta(days=7), dedupe=True)
            n += 1
        if ledger.is_overdue(line, c):
            overdue_ids.add(line.id)
    if overdue_ids:
        await kv_set(db, f"snapshot:overdue:{q}", sorted(overdue_ids))
    await db.flush()
    return {"qconfirm": n}


async def monthly(db: AsyncSession) -> dict:
    """每月初提醒关账复核员：上月须在 3 日前完成中台关账。"""
    today = clock.today()
    prev = (today.replace(day=1) - timedelta(days=1))
    period = period_of(prev)
    due = datetime.combine(today.replace(day=3), time(23, 59))
    for f in await ledger.duty_users(db, "FINANCE", "recon:close"):
        await add_todo(db, f.id, "CLOSE_REMIND", f"请在 3 日前完成 {period} 中台关账", "period",
                       int(period.replace("-", "")), due_at=due, dedupe=True)
    return {"period": period}


# ------------------------------------------------------------------ 调度入口
async def _is_due(db: AsyncSession, name: str, key: str) -> bool:
    jr = await get_job(db, name)
    return not (jr and jr.last_key == key)


async def _mark_done(db: AsyncSession, name: str, key: str) -> None:
    await save_job(db, name, last_key=key, last_run_at=clock.now())
    if not db.in_nested_transaction():
        await db.commit()


async def tick(db: AsyncSession) -> dict:
    today = clock.today()
    day_key = today.isoformat()
    run_daily = await _is_due(db, "daily", day_key)
    # 每天首次巡检先同步金蝶物料档案（游标分页+分批提交）再拉单据，每一步独立提交立即可见
    mat_res = await _step(db, "material_sync", master_sync.daily_sync) if run_daily else _UNSET
    out = {"quarter_hour": await quarter_hour(db, run_recon_card=not run_daily)}
    if run_daily:
        out["daily"] = await daily(db, material_sync_res=mat_res)
        # 每日对账/超期巡检跑完后再执行消息卡定时汇总，保证当天首次巡检若正好落在汇总时间点也能包含最新数据
        out["quarter_hour"]["recon_card"] = await _step(db, "recon_card", wecom.run_recon_card_jobs)
        out["quarter_hour"]["card_policy"] = await _step(db, "card_policy", wecom.run_card_policy_jobs)
        await _mark_done(db, "daily", day_key)
    y, w, _ = today.isocalendar()
    week_key = f"{y}-W{w:02d}"
    if await _is_due(db, "weekly", week_key):
        out["weekly"] = await _step(db, "weekly", weekly)
        await _mark_done(db, "weekly", week_key)
    q_key = quarter_of(today)
    if await _is_due(db, "quarterly", q_key):
        out["quarterly"] = await _step(db, "quarterly", quarterly)
        await _mark_done(db, "quarterly", q_key)
    m_key = period_of(today)
    if await _is_due(db, "monthly", m_key):
        out["monthly"] = await _step(db, "monthly", monthly)
        await _mark_done(db, "monthly", m_key)
    return out


async def tick_locked(db: AsyncSession) -> dict | None:
    """生产环境调度入口：拿不到 MySQL 命名锁说明另一实例在跑，直接跳过。"""
    async with try_mysql_lock(db, "rmlm_tick", 0) as acquired:
        if not acquired:
            return None
        return await tick(db)

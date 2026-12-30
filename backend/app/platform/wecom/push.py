"""企业微信推送与原生「待办」双通道协同同步（单向注册到 services.hooks，不反向侵入 common.py）。

通道划分（双通道协同 + 兜底）：
- 纯通知类（is_notice=True，如审核结果、4 小时催审、三级挂账、代提交提醒）：
  走企业微信自建应用消息通道（POST /cgi-bin/message/send 文本卡片）。
- 需处理待办（is_notice=False，全部业务待办如审核、待开单、待签收、转交确认、超期等）：
  1) 在企业微信客户端内（User-Agent 含 wxwork）提交时：通过响应头 X-WeCom-Todos 通知前端自动唤起
     JS-SDK ww.createTodo 写入企微原生「待办」并回传 todoId 绑定；因企微原生待办本身不支持超链接跳转，
     绑定成功后后端自动给处理人补发一条可点击直达系统页面的应用消息卡片（已发过的不重复发）；
     若用户取消或客户端不支持/无权限，前端调用 /api/wecom/todos/fallback 同样兜底发提醒卡片；
  2) 在普通电脑浏览器提交，或由后台定时任务 / 外部同步产生时：因无法调起前端 JS-SDK，
     服务端自动推送企微自建应用提醒卡片，避免漏单；处理人在企微内也可在「我的待办」补录原生待办；
  3) 站内待办关闭时，后端自动调 POST /cgi-bin/todo/update 将绑定的企微原生待办置为已完成（失败定时补发）。
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Callable
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import clock
from ...core.config import APP_NAME, settings
from ...core.errors import BizError
from ...db.models import Todo, User
from ..policies.eligibility import eligible_ids, is_clearing
from ..policies.ops_alerts import restricted_alert
from ..hooks import (
    check_approval_reminders,
    register_todo_batch_hook,
    register_todo_bulk_preparer,
    register_todo_closed_hook,
    register_todo_deleted_hook,
    register_todo_hook,
)
from .client import WeComClient, make_client
from .constants import MAX_TODO_ATTENDEES, MAX_TRIES, WeComError
from . import escalation, policy, recon_card

log = logging.getLogger("rmlm.wecom")

KIND_NAMES = {
    "APPROVE": "待审核",
    "ISSUE": "待开单",
    "SIGN": "待签收",
    "TRANSFER_CONFIRM": "待确认转交",
    "TRANSFER_ASSIGN": "待指派转交",
    "RETURN_DOC": "待核销退库",
    "LINE_APPROVE": "待审续期/改期",
    "REVERSAL_REVIEW": "待复核冲销",
    "RECON_CONFIRM": "待确认对账",
    "RECON_CLOSE": "待关账复核",
    "DICT_APPROVE": "待批字典变更",
    "OVERDUE": "超期处理",
    "PROJECT_CLOSED": "结项清零",
    "RENEW_REMIND": "续期提醒",
    "LAB_CONCLUSION": "回填实验结论",
    "QCONFIRM": "季度在用确认",
    "UNFREEZE": "待解冻",
    "CLOSE_REMIND": "关账提醒",
    "ERP_UNBOUND": "补登领用行",
    "LOCKED_LINE": "锁行修正",
    "OFFBOARD": "离职清零",
    "ERP_UNPOSTED": "单据反审核",
    "SYNC_FAIL": "同步失败",
    "JOB_FAIL": "定时任务出错",
    "NOTICE": "通知",
}

# 单次 HTTP 请求上下文：
# - _req_todo_bucket：收集本次企微客户端请求中已提交的非通知待办 ID（写回 X-WeCom-Todos 响应头）
# - _req_in_wecom：标识本次请求是否来自企业微信客户端（UA 含 wxwork）；非企微客户端或后台定时任务自动走消息卡片兜底
_req_todo_bucket: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar(
    "rmlm_wecom_req_todos",
    default=None,
)
_req_in_wecom: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "rmlm_wecom_in_client",
    default=False,
)


def begin_request_todos(in_wecom: bool = False) -> tuple[list[int], tuple[contextvars.Token, contextvars.Token]]:
    """中间件进入请求时调用：记录是否企微客户端，并准备可变列表收集本次请求已提交的待办 ID。"""
    bucket: list[int] = []
    return bucket, (_req_todo_bucket.set(bucket), _req_in_wecom.set(bool(in_wecom)))


def end_request_todos(tokens: tuple[contextvars.Token, contextvars.Token]) -> None:
    bucket_tok, wx_tok = tokens
    _req_todo_bucket.reset(bucket_tok)
    _req_in_wecom.reset(wx_tok)


def is_wecom_request() -> bool:
    return bool(_req_in_wecom.get())


def link_of(t: Todo) -> str:
    base = settings.public_url
    if t.is_notice and t.level == 2:
        return base + "/m/todos"
    # 单条业务卡片沿用站内待办的对象主键；汇总卡片仍使用推送设置指定的入口。
    event_paths = {
        "LINE_APPROVE": "/m/approve?event=",
        "TRANSFER_CONFIRM": "/m/todos?transfer=",
        "TRANSFER_ASSIGN": "/ledger?ext=1&event=",
        "REVERSAL_REVIEW": "/recon?tab=reversals&event=",
        "RETURN_DOC": "/returns?view=pending&event=",
    }
    paths = {
        "event": event_paths.get(t.kind),
        "dictchange": "/dicts?change=",
        "docrecon": "/recon?tab=docs&record=",
        "erpdoc": "/erp?doc=",
        "erpline": "/issue?view=unbound&line=",
        "user": "/team?user=",
        "req": "/issue?req=" if t.kind == "ISSUE" else "/m/req/",
        "line": "/m/line/",
    }
    prefix = paths.get(t.ref_type)
    if prefix and t.ref_id and t.ref_id > 0:
        path = f"{prefix}{t.ref_id}"
    elif t.ref_type == "period" and t.ref_id:
        year, month = divmod(t.ref_id, 100)
        path = "/recon?tab=close"
        if 1000 <= year <= 9999 and 1 <= month <= 12:
            path += f"&period={year}-{month:02d}"
    elif t.kind in ("APPROVE", "LINE_APPROVE"):
        path = "/m/approve"
    else:
        path = "/m/todos"
    return base + path


def card_of(t: Todo) -> tuple[str, str]:
    kind = "通知" if t.is_notice else KIND_NAMES.get(t.kind, "待办")
    lines = [f"{kind} · {t.created_at:%m-%d %H:%M}"]
    if t.due_at:
        lines.append(f"请在 {t.due_at:%m-%d %H:%M} 前处理")
    if t.level >= 2:
        lines.append("已升级")
    if not t.is_notice:
        lines.append("已同步企微待办，点击直接进入系统处理" if t.wecom_todo_id else "点击直接进入系统处理")
    return t.title, "\n".join(lines)


def todo_content_of(t: Todo, *, title_override: str | None = None) -> str:
    """生成企业微信原生待办文案：简明标题 + 应用入口提示（企微原生待办不支持超链接，跳转由配套应用消息卡片承载）。"""
    title = (title_override or t.title or "").strip()
    return f"{title}（请在「{APP_NAME}」处理）"


async def partition_todo_drafts(db: AsyncSession, todos: list[Todo]) -> tuple[list[dict], list[int]]:
    """把一组未完成且未同步的非通知待办，按同一业务事项聚合为 ww.createTodo 预填草稿。

    企微官方限制单条原生待办最多 20 位参与人：
    - 参与人 ≤ 20 的事项：合并为 1 条原生待办草稿返回，由前端一次性调起 ww.createTodo；
    - 参与人 > 20 的事项：不再拆成多轮弹窗打断操作人，放入 overflow_todo_ids 交由应用消息卡片兜底推送。
    """
    groups: dict[tuple, list[tuple[Todo, User]]] = {}
    eligible = await eligible_ids(db)
    for t in todos:
        if t.is_notice or t.state != "OPEN" or t.wecom_todo_id or t.user_id not in eligible:
            continue
        u = await db.get(User, t.user_id)
        if not u or not u.active or not u.wecom_userid:
            continue
        if restricted_alert(u, t):
            continue
        key = (t.kind, t.ref_type, t.ref_id, t.level)
        groups.setdefault(key, []).append((t, u))

    now_ts = int(clock.now().timestamp())
    drafts: list[dict] = []
    overflow_todo_ids: list[int] = []
    for (kind, _ref_type, _ref_id, _level), pairs in groups.items():
        by_uid: list[tuple[str, str, list[Todo]]] = []
        uid_index: dict[str, int] = {}
        for t, u in pairs:
            idx = uid_index.get(u.wecom_userid)
            if idx is None:
                uid_index[u.wecom_userid] = len(by_uid)
                by_uid.append((u.wecom_userid, u.name, [t]))
            else:
                by_uid[idx][2].append(t)

        chunk_todos = [t for _, _, ts in by_uid for t in ts]
        if len(by_uid) > MAX_TODO_ATTENDEES:
            overflow_todo_ids.extend(t.id for t in chunk_todos if t.push_state is None)
            continue

        attendees = [uid for uid, _, _ in by_uid]
        attendee_names = [name for _, name, _ in by_uid]
        rep = next((t for t in chunk_todos if not (t.title or "").endswith("【代理】")), chunk_todos[0])
        title = (rep.title or "").strip()
        if len(attendees) > 1 and title.endswith("【代理】"):
            title = title[: -len("【代理】")].strip()
        dues = [t.due_at for t in chunk_todos if t.due_at is not None]
        end_time: int | None = None
        if dues:
            ts = int(min(dues).timestamp())
            if ts > now_ts:
                end_time = ts
        drafts.append({
            "todo_ids": [t.id for t in chunk_todos],
            "kind": kind,
            "kind_name": KIND_NAMES.get(kind, "待办"),
            "title": title,
            "content": todo_content_of(rep, title_override=title),
            "attendees": attendees,
            "attendee_names": attendee_names,
            "end_time": end_time,
        })
    return drafts, overflow_todo_ids


async def build_todo_drafts(db: AsyncSession, todos: list[Todo]) -> list[dict]:
    """把一组未完成且未同步的非通知待办，按同一业务事项聚合为 ww.createTodo 预填草稿（单事项超过 20 人自动跳过）。"""
    drafts, _ = await partition_todo_drafts(db, todos)
    return drafts


async def _queue_card_push(db: AsyncSession, t: Todo, queue: list[int], *, after_native_bind: bool = False) -> bool:
    """将单条待办按统一消息卡策略排入推送队列（返回是否排入即时发送队列）。"""
    act = await policy.todo_card_action(db, t, after_native_bind=after_native_bind)
    if act == "SEND":
        t.push_state = "PENDING"
        queue.append(t.id)
        return True
    if act == "WAIT":
        t.push_state = "WAIT"
    return False


async def bind_wecom_todo(db: AsyncSession, todos: list[Todo], wecom_todo_id: str) -> dict:
    """将前端 ww.createTodo 返回的 todoId 绑定到站内待办；
    - 仍为 OPEN 时：同时补发可点击直达系统页面的应用消息卡片（已发过的不重复发）；
    - 若绑定时站内已关闭：立刻排入销项，不补发卡片。
    """
    wid = (wecom_todo_id or "").strip()
    if not wid:
        raise BizError("缺少企业微信待办 ID")
    if len(wid) > 128:
        raise BizError("企业微信待办 ID 长度超出限制")

    bound = 0
    pushed = 0
    push_queue = db.info.setdefault("wecom_push", [])
    for t in todos:
        if t.is_notice:
            continue
        t.wecom_todo_id = wid
        t.wecom_todo_tries = 0
        if t.state == "OPEN":
            t.wecom_todo_state = "OPEN"
            if settings.wecom_enabled and t.push_state is None:
                if await _queue_card_push(db, t, push_queue, after_native_bind=True):
                    pushed += 1
        else:
            t.wecom_todo_state = "CLOSING"
            db.info.setdefault("wecom_todo_close", []).append(t.id)
        bound += 1
    await db.flush()
    return {"ok": True, "bound": bound, "wecom_todo_id": wid, "pushed": pushed}


async def fallback_push_todos(db: AsyncSession, todos: list[Todo]) -> dict:
    """企微内唤起 ww.createTodo 取消或失败时，兜底改发企微自建应用提醒卡片（已绑定或已发过的不重复发）。"""
    queued = 0
    if not settings.wecom_enabled:
        return {"ok": True, "queued": 0}
    queue = db.info.setdefault("wecom_push", [])
    for t in todos:
        if t.is_notice or t.state != "OPEN" or t.wecom_todo_id or t.push_state is not None:
            continue
        if await _queue_card_push(db, t, queue):
            queued += 1
    await db.flush()
    return {"ok": True, "queued": queued}


async def mark_pending(db: AsyncSession, t: Todo) -> None:
    """待办创建钩子：
    - 纯通知类（is_notice=True）、普通浏览器/后台定时任务，或策略关闭了「企微原生待办自动弹窗」（默认关闭）：
      直接按统一策略排入企微自建应用消息卡片推送队列（后台静默推送，零弹窗）；
    - 当策略已开启 auto_native_todo_popup 且来自企微客户端（UA 含 wxwork）时：
      记入 X-WeCom-Todos 交由前端调 ww.createTodo 创建原生待办（单事项超 20 人仍自动降级为消息卡片）。
    """
    if not settings.wecom_enabled:
        return
    if t.is_notice or not is_wecom_request() or not await policy.auto_native_todo_popup_enabled(db):
        await _queue_card_push(db, t, db.info.setdefault("wecom_push", []))
        return
    u = await db.get(User, t.user_id)
    if u is None or not u.wecom_userid or not u.active or await is_clearing(db, u):
        return
    db.info.setdefault("wecom_todo_created", []).append(t.id)


async def prepare_todos_bulk(db: AsyncSession, rows: list[dict]) -> bool:
    """批量写入待办前一次性评估企微推送策略（避免 N+1 查 sys_setting）。
    若整批均无需即时推送也无需弹窗建原生待办（仅 SKIP/WAIT），原地写好 push_state 并返回 False 允许纯批量 INSERT。"""
    if not settings.wecom_enabled or not rows:
        return False
    pol = await policy.get_policy(db)
    recon_cfg = await recon_card.get_config(db)
    popup_on = is_wecom_request() and await policy.auto_native_todo_popup_enabled(db, policy=pol)
    if popup_on and any(not r.get("is_notice") for r in rows):
        return True
    now = clock.now()
    for r in rows:
        stub = SimpleNamespace(**r)
        act = await policy.todo_card_action(db, stub, policy=pol, recon_cfg=recon_cfg, now=now)
        if act == "SEND":
            return True
        if act == "WAIT":
            r["push_state"] = "WAIT"
    return False


async def mark_pending_batch(db: AsyncSession, todos: list[Todo]) -> None:
    """批量待办创建钩子：仅加载一次全局策略与对账配置，按批次排入推送或原生待办队列。"""
    if not settings.wecom_enabled or not todos:
        return
    pol = await policy.get_policy(db)
    recon_cfg = await recon_card.get_config(db)
    popup_on = is_wecom_request() and await policy.auto_native_todo_popup_enabled(db, policy=pol)
    now = clock.now()
    push_queue = db.info.setdefault("wecom_push", [])
    users_by_id: dict[int, User] = {}
    if popup_on:
        uids = sorted({t.user_id for t in todos if not t.is_notice} & await eligible_ids(db))
        if uids:
            users_by_id = {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(uids)))).all()}
    for t in todos:
        if t.is_notice or not popup_on:
            act = await policy.todo_card_action(db, t, policy=pol, recon_cfg=recon_cfg, now=now)
            if act == "SEND":
                t.push_state = "PENDING"
                push_queue.append(t.id)
            elif act == "WAIT":
                t.push_state = "WAIT"
            continue
        u = users_by_id.get(t.user_id)
        if u is None or not u.wecom_userid or not u.active:
            continue
        db.info.setdefault("wecom_todo_created", []).append(t.id)


async def mark_todo_closing(db: AsyncSession, todo_ids: list[int]) -> None:
    """待办关闭钩子：已绑定企微原生待办的记录排入销项队列，事务提交后调用 todo/update 标记完成。"""
    if not settings.wecom_enabled or not todo_ids:
        return
    rows = list(
        (
            await db.scalars(
                select(Todo).where(
                    Todo.id.in_(todo_ids),
                    Todo.wecom_todo_id.is_not(None),
                    Todo.wecom_todo_state == "OPEN",
                )
            )
        ).all()
    )
    if not rows:
        return
    queue = db.info.setdefault("wecom_todo_close", [])
    for t in rows:
        t.wecom_todo_state = "CLOSING"
        queue.append(t.id)
    await db.flush()


_PUSH_BATCH_SIZE = 500


async def push_pending(
    db: AsyncSession,
    ids: list[int] | None = None,
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """发送待推送的企微消息卡片（纯通知类、原生待办配套直达卡片、以及普通浏览器/后台任务/唤起失败的兜底卡片）。"""
    pol = recon_cfg = None

    async def has_copies(t: Todo) -> bool:
        # 只有升级事项跨页才需要提前读取抄送设置。
        nonlocal pol, recon_cfg
        channel, _, _ = policy.classify_todo(t)
        if channel == "recon":
            recon_cfg = recon_cfg or await recon_card.get_config(db)
            return bool(recon_cfg.get("extra_user_ids"))
        if channel in ("erp_alerts", "ledger_alerts"):
            pol = pol or await policy.get_policy(db)
            return bool(pol[channel].get("extra_user_ids"))
        return False

    todos = await escalation.read_batch(db, "PENDING", ids, _PUSH_BATCH_SIZE, has_copies=has_copies)
    stats = {"sent": 0, "failed": 0}
    if not todos:
        return stats
    buckets: dict[str, list[Todo]] = {
        "direct": [],
        "recon": [],
        "erp_alerts": [],
        "ledger_alerts": [],
        "ops_alerts": [],
    }
    reminders = []
    for t in todos:
        ch, code, _ = policy.classify_todo(t)
        if ch == "instant_notices" and code == "APPROVE_REMIND_4H":
            reminders.append(t)
        if ch in ("recon", "erp_alerts", "ledger_alerts", "ops_alerts"):
            buckets[ch].append(t)
        else:
            buckets["direct"].append(t)

    if buckets["direct"]:
        if reminders:
            # 首发和重试都可能跨过代理截止时间，不能仅依赖上一轮定时改派。
            await check_approval_reminders(db, reminders)
        pol = pol or await policy.get_policy(db)
        parents = await escalation.sources(db, buckets["direct"])
        user_ids = {t.user_id for t in buckets["direct"]}
        users = {u.id: u for u in await db.scalars(select(User).where(User.id.in_(user_ids)))}
        groups: dict[tuple, list[Todo]] = {}
        for t in buckets["direct"]:
            if t.push_state != "PENDING":
                continue
            u = users.get(t.user_id)
            if ((not t.is_notice or t.level == 2) and t.state != "OPEN") or not u or not u.active or not u.wecom_userid:
                t.push_state = None
                continue
            if await policy.todo_card_action(db, t, policy=pol, after_native_bind=bool(t.wecom_todo_id)) != "SEND":
                t.push_state = None
                continue
            key = escalation.group_key(t, parents, by_person=True)
            groups.setdefault(key, []).append(t)
        own = client is None
        cli = client or client_factory()
        try:
            for group in groups.values():
                first = group[0]
                title, desc = escalation.merged_card(group, parents, *card_of(first))
                try:
                    await cli.send_card([users[first.user_id].wecom_userid], title, desc, link_of(first))
                    for t in group:
                        t.push_state = "SENT"
                    stats["sent"] += 1
                except WeComError as e:
                    for t in group:
                        t.push_tries += 1
                        if t.push_tries >= MAX_TRIES:
                            t.push_state = "FAIL"
                    stats["failed"] += 1
                    log.warning("push notice todo %s (%s rows) failed: %s", first.id, len(group), e)
        finally:
            if own:
                await cli.close()
    if buckets["recon"]:
        r_stats = await recon_card.send_realtime_todos(db, buckets["recon"], client=client, client_factory=client_factory)
        stats["sent"] += r_stats["sent"]
        stats["failed"] += r_stats["failed"]
    for ch in ("erp_alerts", "ledger_alerts", "ops_alerts"):
        if buckets[ch]:
            m_stats = await policy.send_managed_realtime_todos(db, ch, buckets[ch], client=client, client_factory=client_factory)
            stats["sent"] += m_stats["sent"]
            stats["failed"] += m_stats["failed"]
    await db.flush()
    return stats


async def close_pending_todos(
    db: AsyncSession,
    ids: list[int] | None = None,
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """同步关闭已绑定的企业微信原生待办（POST /cgi-bin/todo/update）。"""
    stmt = (
        select(Todo)
        .where(Todo.wecom_todo_state == "CLOSING", Todo.wecom_todo_id.is_not(None))
        .order_by(Todo.id)
        .limit(500)
    )
    if ids:
        stmt = stmt.where(Todo.id.in_(ids))
    todos = list((await db.scalars(stmt)).all())
    stats = {"closed": 0, "failed": 0}
    if not todos:
        return stats

    by_wid: dict[str, list[Todo]] = {}
    for t in todos:
        if t.wecom_todo_id:
            by_wid.setdefault(t.wecom_todo_id, []).append(t)

    own = client is None
    client = client or client_factory()
    try:
        for wid, group in by_wid.items():
            still_open = await db.scalar(
                select(Todo.id)
                .where(Todo.wecom_todo_id == wid, Todo.state == "OPEN")
                .limit(1)
            )
            try:
                if still_open is None:
                    await client.update_todo(wid, status=0)
                else:
                    attendees = []
                    seen_uids: set[str] = set()
                    for t in group:
                        u = await db.get(User, t.user_id)
                        if u and u.wecom_userid and u.wecom_userid not in seen_uids:
                            seen_uids.add(u.wecom_userid)
                            attendees.append({"userid": u.wecom_userid, "status": 0})
                    if attendees:
                        await client.update_todo(wid, attendees=attendees)
                for t in group:
                    t.wecom_todo_state = "CLOSED"
                stats["closed"] += 1
            except WeComError as e:
                for t in group:
                    t.wecom_todo_tries += 1
                    if t.wecom_todo_tries >= MAX_TRIES:
                        t.wecom_todo_state = "CLOSE_FAIL"
                stats["failed"] += 1
                log.warning("close wecom todo %s failed: %s", wid, e)
    finally:
        if own:
            await client.close()
    await db.flush()
    return stats


async def _prepare_request_todos(session: AsyncSession) -> None:
    """事务提交前分流企微客户端内产生的新待办：
    同一业务事项去重参与人超过企微原生待办上限（20 人）时，自动降级为服务端应用消息卡片推送，
    避免前端连续弹出多个阻塞式 ww.createTodo 面板或因截断漏推。
    """
    raw_ids = session.info.get("wecom_todo_created")
    if not raw_ids or not settings.wecom_enabled:
        return
    ids = list(dict.fromkeys(raw_ids))
    rows = list((await session.scalars(select(Todo).where(Todo.id.in_(ids)).order_by(Todo.id))).all())
    if not rows:
        session.info["wecom_todo_created"] = []
        return

    groups: dict[tuple, list[tuple[Todo, str]]] = {}
    eligible = await eligible_ids(session)
    for t in rows:
        if t.is_notice or t.state != "OPEN" or t.wecom_todo_id or t.user_id not in eligible:
            continue
        u = await session.get(User, t.user_id)
        if not u or not u.active or not u.wecom_userid:
            continue
        key = (t.kind, t.ref_type, t.ref_id, t.level)
        groups.setdefault(key, []).append((t, u.wecom_userid))

    keep_ids: list[int] = []
    downgraded: list[Todo] = []
    for pairs in groups.values():
        unique_uids = dict.fromkeys(uid for _, uid in pairs)
        if len(unique_uids) > MAX_TODO_ATTENDEES:
            downgraded.extend(t for t, _ in pairs)
        else:
            keep_ids.extend(t.id for t, _ in pairs)

    if downgraded:
        push_queue = session.info.setdefault("wecom_push", [])
        for t in downgraded:
            if t.push_state is None:
                await _queue_card_push(session, t, push_queue)
        await session.flush()
        log.info(
            "wecom native todo downgraded %d todos (>%d attendees) to app message card",
            len(downgraded),
            MAX_TODO_ATTENDEES,
        )
    session.info["wecom_todo_created"] = keep_ids


def _collect_request_todos(session: AsyncSession) -> None:
    ids = session.info.pop("wecom_todo_created", None)
    if not ids or not settings.wecom_enabled:
        return
    bucket = _req_todo_bucket.get()
    if bucket is not None:
        bucket.extend(ids)


def _drop_request_todos(session: AsyncSession) -> None:
    session.info.pop("wecom_todo_created", None)


_bg_tasks: set[asyncio.Task] = set()


async def mark_todos_deleted(db: AsyncSession, todos: list[Todo]) -> None:
    """待办物理删除钩子：清理内存队列中已删待办，并将仍处于 OPEN/CLOSING 的企微原生待办排入脱钩销项队列。"""
    if not todos:
        return
    del_ids = {t.id for t in todos}
    for key in ("wecom_push", "wecom_todo_close", "wecom_todo_created"):
        cur = db.info.get(key)
        if cur:
            db.info[key] = [i for i in cur if i not in del_ids]
    if not settings.wecom_enabled:
        return
    by_wid: dict[str, list[Todo]] = {}
    for t in todos:
        if t.wecom_todo_id and t.wecom_todo_state in ("OPEN", "CLOSING"):
            by_wid.setdefault(t.wecom_todo_id, []).append(t)
    if not by_wid:
        return
    detached = db.info.setdefault("wecom_todo_close_detached", [])
    for wid, group in by_wid.items():
        still_open = await db.scalar(
            select(Todo.id)
            .where(Todo.wecom_todo_id == wid, Todo.state == "OPEN", Todo.id.not_in(del_ids))
            .limit(1)
        )
        if still_open is None:
            detached.append({"wecom_todo_id": wid, "close_all": True, "attendees": []})
        else:
            attendees = []
            seen_uids: set[str] = set()
            for t in group:
                u = await db.get(User, t.user_id)
                if u and u.wecom_userid and u.wecom_userid not in seen_uids:
                    seen_uids.add(u.wecom_userid)
                    attendees.append({"userid": u.wecom_userid, "status": 0})
            if attendees:
                detached.append({"wecom_todo_id": wid, "close_all": False, "attendees": attendees})


async def close_detached_todos(
    items: list[dict],
    client: WeComClient | None = None,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """对已物理删除但原绑定过企微原生待办的条目执行一次性异步销项。"""
    stats = {"closed": 0, "failed": 0}
    if not items:
        return stats
    own = client is None
    client = client or client_factory()
    try:
        for item in items:
            wid = item.get("wecom_todo_id")
            if not wid:
                continue
            try:
                if item.get("close_all"):
                    await client.update_todo(wid, status=0)
                elif item.get("attendees"):
                    await client.update_todo(wid, attendees=item["attendees"])
                else:
                    continue
                stats["closed"] += 1
            except WeComError as e:
                stats["failed"] += 1
                log.warning("close detached wecom todo %s failed: %s", wid, e)
    finally:
        if own:
            await client.close()
    return stats


def _push_after_commit(session: AsyncSession) -> None:
    push_ids = session.info.pop("wecom_push", None)
    close_ids = session.info.pop("wecom_todo_close", None)
    detached_closes = session.info.pop("wecom_todo_close_detached", None)
    if (not push_ids and not close_ids and not detached_closes) or not settings.wecom_enabled:
        return

    async def run() -> None:
        from ...db import SessionLocal

        async with SessionLocal() as db:
            try:
                if push_ids:
                    await push_pending(db, push_ids)
                if close_ids:
                    await close_pending_todos(db, close_ids)
                if detached_closes:
                    await close_detached_todos(detached_closes)
                await db.commit()
            except Exception:  # noqa: BLE001  推送/销项失败留给定时任务补发
                await db.rollback()
                log.exception("wecom async sync failed")

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(run(), name="wecom-push")
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


def _drop_on_rollback(session: AsyncSession) -> None:
    session.info.pop("wecom_push", None)
    session.info.pop("wecom_todo_close", None)
    session.info.pop("wecom_todo_close_detached", None)
    session.info.pop("wecom_todo_created", None)


_req_hook_installed = False
_installed = False


def install_request_todo_hook() -> None:
    """安装异步会话提交钩子：将本次请求已提交的非通知待办 ID 收集到请求上下文。"""
    global _req_hook_installed
    register_todo_hook(mark_pending)
    register_todo_batch_hook(mark_pending_batch)
    register_todo_bulk_preparer(prepare_todos_bulk)
    register_todo_closed_hook(mark_todo_closing)
    register_todo_deleted_hook(mark_todos_deleted)
    if _req_hook_installed:
        return
    from ...db import register_session_hooks

    register_session_hooks(
        before_commit=_prepare_request_todos,
        after_commit=_collect_request_todos,
        after_rollback=_drop_request_todos,
    )
    _req_hook_installed = True


def install_push_hook() -> None:
    """应用启动时调用：事务提交后在事件循环上异步推送通知消息与同步销项企微原生待办。"""
    global _installed
    install_request_todo_hook()
    if _installed:
        return
    from ...db import register_session_hooks

    register_session_hooks(
        after_commit=_push_after_commit,
        after_rollback=_drop_on_rollback,
    )
    _installed = True


async def retry_pending(
    db: AsyncSession,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict | None:
    """每 15 分钟补发：先清理已被策略关闭/转汇总的历史积压队列，再补发未发出的消息卡与原生待办销项。"""
    if not settings.wecom_enabled:
        return None
    try:
        await policy.clear_suppressed_queue(db)
        push_stats = await push_pending(db, client_factory=client_factory)
        close_stats = await close_pending_todos(db, client_factory=client_factory)
        return {
            "sent": push_stats["sent"],
            "failed": push_stats["failed"],
            "todo_closed": close_stats["closed"],
            "todo_close_failed": close_stats["failed"],
        }
    except Exception as e:  # noqa: BLE001
        log.exception("wecom retry failed")
        return {"error": str(e)[:200]}


# 模块加载时向基础待办钩子单向注册；未开启 wecom_enabled 时钩子直接短路返回
register_todo_hook(mark_pending)
register_todo_batch_hook(mark_pending_batch)
register_todo_bulk_preparer(prepare_todos_bulk)
register_todo_closed_hook(mark_todo_closing)
register_todo_deleted_hook(mark_todos_deleted)

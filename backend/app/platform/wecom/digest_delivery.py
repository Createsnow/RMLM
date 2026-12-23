"""定时汇总逐人比对和投递。预览与手动发送始终使用本次完整名单。"""
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from ..common import JobState, kv_get, kv_set, put_job
from .client import WeComClient
from .constants import WeComError
from .send_review import verify_send_review

log = logging.getLogger("rmlm.wecom.digest")


def recipient_signature(wecom_userid: str, items: list[tuple]) -> str:
    """包含绑定身份和该人全部业务事项，忽略展示条数、卡片生成时间和查询顺序。"""
    raw = json.dumps([wecom_userid, sorted(items)], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _same_run(retry: dict, slot: str, now: datetime, interval: timedelta) -> datetime | None:
    """固定时间点按槽位归并。间隔模式的槽位包含巡检时间，按首次尝试时间计算下次到点。"""
    if not isinstance(retry, dict) or not isinstance(retry.get("pending"), list):
        return None
    try:
        started = datetime.fromisoformat(retry["started"])
        if retry["slot"] == slot or (
            slot.startswith("iv:") and retry["slot"].startswith("iv:") and started <= now < started + interval
        ):
            return started
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return None


async def deliver_digest(
    db: AsyncSession,
    channel: str,
    cfg: dict,
    payload: dict,
    *,
    job: JobState,
    slot: str | None,
    now: datetime,
    interval_slack: timedelta,
    force: bool,
    confirm_token: str | None,
    client: WeComClient | None,
    client_factory: Callable[[], WeComClient],
    send_card: Callable,
) -> dict:
    """仅成功的自动投递更新个人基线。部分失败时，同一时段仅重试失败且仍有资格的人。"""
    if force and confirm_token is not None:
        verify_send_review(channel, cfg, payload, confirm_token)
    key = f"wecom_digest:{job.name}"
    signatures = payload["_recipient_signatures"]
    messages = payload["messages"]
    delivered: dict[str, str] = {}
    started = now
    unchanged = 0
    retrying = False
    if not force:
        assert slot is not None
        # 独立于公开的 last_result 存储。旧版本只有通道级摘要，首次正常发送再建立个人基线。
        state = await kv_get(db, key)
        if not isinstance(state, dict):
            state = {}
        previous = state.get("delivered")
        if isinstance(previous, dict):
            # 清除本轮已无事项、已取消抄送或解绑人员的记录，恢复时能重新收到提醒。
            delivered = {uid: previous[uid] for uid in signatures if uid in previous}
        retry = state.get("retry") or {}
        interval = timedelta(minutes=cfg.get("interval_minutes") or 60) - interval_slack
        first = _same_run(retry, slot, now, interval)
        if first is not None:
            retrying = True
            started, slot = first, retry["slot"]
            pending = set(retry["pending"])
            messages = [m for m in messages if str(m["user_id"]) in pending]
        if cfg.get("only_on_change"):
            before = len(messages)
            messages = [
                m for m in messages
                if signatures[str(m["user_id"])] != delivered.get(str(m["user_id"]))
            ]
            unchanged = before - len(messages)

    counts = {k: payload[k] for k in (
        "matched_items", "matched_diffs", "claim_count", "resolve_count", "escalate_count"
    ) if k in payload}
    summary = {
        **counts, "sent": 0, "failed": 0, "recipient_count": len(messages),
        "unchanged_count": unchanged, "manual": force, "signature": payload["signature"],
    }
    pending_ids: list[str] = []
    errors: list[str] = []
    if not messages:
        if payload.get("recipient_warnings"):
            summary["skipped"] = "请先修正存在全员误发风险的接收岗位"
        elif unchanged:
            summary["skipped"] = "与上次推送相比无变化"
        elif retrying:
            summary["skipped"] = "本次失败名单已无符合条件的待发事项"
        elif not counts.get("matched_items") and not counts.get("matched_diffs") and not counts["escalate_count"]:
            summary["skipped"] = "当前无符合条件的未平对账差异" if channel == "recon" else "当前无符合条件的待处理事项"
        else:
            summary["skipped"] = "没有符合权限和企业微信绑定条件的接收人"
    else:
        own = client is None
        client = client or client_factory()
        try:
            for msg in messages:
                uid = str(msg["user_id"])
                try:
                    await send_card(
                        client, [msg["wecom_userid"]], msg["title"], msg["description"], msg["url"],
                        btntxt=msg["btn_text"],
                    )
                    summary["sent"] += 1
                    delivered[uid] = signatures[uid]
                except WeComError as e:
                    summary["failed"] += 1
                    pending_ids.append(uid)
                    errors.append(f"{msg['user_name']}：{e}")
                    log.warning("send %s digest to %s failed: %s", channel, msg["wecom_userid"], e)
        finally:
            if own:
                await client.close()

    if not force:
        updated = {"delivered": delivered}
        if pending_ids:
            # 不提前消费调度槽位。重试前重新按最新权限和待办构建卡片，避免缓存陈旧正文或收件人。
            updated["retry"] = {"slot": slot, "started": started.isoformat(), "pending": pending_ids}
        else:
            job.last_key = slot
            job.last_run_at = started
        if updated != state:
            await kv_set(db, key, updated)
        job.last_result = json.dumps(summary, ensure_ascii=False)
        await put_job(db, job)
    out = {**summary, "unlinked_recipients": payload["unlinked_recipients"]}
    if errors:
        out["errors"] = errors[:20]
    return out

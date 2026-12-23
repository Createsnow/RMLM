"""管理员手动汇总的短期确认凭据。按最终发送名单校验，预览本身不入队。"""
from __future__ import annotations

import hmac
import json

from ...core import clock
from ...core.config import settings
from ...core.errors import BizError


def _review_tag(channel: str, cfg: dict, payload: dict, prefix: str) -> str:
    # 排除随分钟变化的卡片时间戳，绑定规范化配置、业务集合及逐人发送范围。
    recipients = sorted(
        (m["user_id"], m["wecom_userid"], m["user_name"], m.get("item_count"),
         m.get("claim_count"), m.get("resolve_count"), m.get("escalate_count"))
        for m in payload["messages"]
    )
    data = json.dumps(
        ["wecom:manual", prefix, channel, cfg, payload.get("signature"), payload.get("_recipient_signatures"), recipients],
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hmac.digest(settings.jwt_secret.encode(), data.encode(), "sha256").hex()


def review_fields(channel: str, cfg: dict, payload: dict, reviewer_id: int | None) -> dict:
    extras = set(cfg.get("extra_user_ids") or [])
    cc = [m["user_name"] for m in payload["messages"] if m["user_id"] in extras]
    fields = {"cc_names": cc, "auto_enabled": cfg["enabled"], "mode": cfg["mode"]}
    if reviewer_id and payload["messages"] and settings.wecom_enabled:
        prefix = f"{reviewer_id}.{int(clock.now().timestamp()) + 600}"
        fields["confirm_token"] = prefix + "." + _review_tag(channel, cfg, payload, prefix)
    return fields


def require_send_review(body: dict, user_id: int) -> str:
    token = body.get("confirm_token")
    if not isinstance(token, str) or not token.startswith(f"{user_id}.") or body.get("confirm_manual") is not True:
        raise BizError("请先预览汇总卡，核对收件人并确认本次手动发送", 409)
    return token


def verify_send_review(channel: str, cfg: dict, payload: dict, confirm_token: str) -> None:
    prefix, _, tag = confirm_token.rpartition(".")
    expiry = prefix.partition(".")[2]
    if (len(expiry) > 12 or not expiry.isascii() or not expiry.isdecimal()
            or int(expiry) <= int(clock.now().timestamp())
            or not tag.isascii() or not hmac.compare_digest(tag, _review_tag(channel, cfg, payload, prefix))):
        raise BizError("预览已失效或配置、事项、收件人发生变化，请重新预览并确认", 409)

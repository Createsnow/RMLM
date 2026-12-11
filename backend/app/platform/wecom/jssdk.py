"""企业微信 JS-SDK 签名生成（用于前端 ww.register + ww.createTodo 原生待办）。"""
from __future__ import annotations

import hashlib
import secrets
import time
from collections.abc import Callable

from ...core.errors import BizError
from .client import WeComClient, make_client


def sign_ticket(
    ticket: str,
    url: str,
    *,
    noncestr: str | None = None,
    timestamp: int | None = None,
) -> dict:
    """按企微官方文档算法对 jsapi_ticket 生成 SHA-1 签名（url 须去除 # 片段且不做 URL 转义）。"""
    clean_url = (url or "").split("#", 1)[0].strip()
    if not clean_url or not clean_url.startswith(("http://", "https://")):
        raise BizError("无效的页面地址")
    nonce = noncestr or secrets.token_hex(8)
    ts = int(time.time()) if timestamp is None else int(timestamp)
    raw = f"jsapi_ticket={ticket}&noncestr={nonce}&timestamp={ts}&url={clean_url}"
    sig = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    return {"timestamp": ts, "nonceStr": nonce, "signature": sig}


async def jssdk_signature(
    url: str,
    *,
    kind: str = "both",
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """返回前端 ww.register 所需的 corp_id、agent_id 及企业 / 应用签名。"""
    clean_url = (url or "").split("#", 1)[0].strip()
    if not clean_url or not clean_url.startswith(("http://", "https://")):
        raise BizError("请提供完整的 http(s) 页面地址")
    if kind not in ("both", "config", "agent"):
        raise BizError("签名类型仅支持 both / config / agent")

    client = client_factory()
    try:
        agent_id: int | str = int(client.agent_id) if str(client.agent_id).isdigit() else client.agent_id
        out: dict = {"corp_id": client.corp_id, "agent_id": agent_id}
        if kind in ("both", "config"):
            out["config"] = sign_ticket(await client.jsapi_ticket("corp"), clean_url)
        if kind in ("both", "agent"):
            out["agent"] = sign_ticket(await client.jsapi_ticket("agent"), clean_url)
        return out
    finally:
        await client.close()

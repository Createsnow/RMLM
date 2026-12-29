"""企业微信网页授权（OAuth 免密登录）。"""
from __future__ import annotations

import secrets
from collections.abc import Callable
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import APP_NAME, settings
from ...core.errors import BizError
from ...db.models import User
from .client import WeComClient, make_client
from .constants import WeComError


def public_base(request_base: str = "") -> str:
    return settings.public_url or request_base.rstrip("/")


async def login_url(
    next_path: str,
    request_base: str = "",
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> dict:
    """生成企微网页授权地址。回调到前端 /login，由前端拿 code 换登录凭证。"""
    if not next_path.startswith("/") or next_path.startswith("//"):
        next_path = "/"
    state = secrets.token_urlsafe(12)
    redirect = f"{public_base(request_base)}/login?next={quote(next_path, safe='/')}"
    client = client_factory()
    try:
        return {"url": client.authorize_url(redirect, state), "state": state}
    finally:
        await client.close()


async def login_by_code(
    db: AsyncSession,
    code: str,
    *,
    client_factory: Callable[[], WeComClient] = make_client,
) -> User:
    client = client_factory()
    try:
        userid = await client.user_by_code(code)
    except WeComError as e:
        raise BizError(f"企业微信登录失败：{e}", 401)
    finally:
        await client.close()
    u = await db.scalar(select(User).where(User.wecom_userid == userid))
    if not u or not u.active:
        raise BizError(f"企业微信账号 {userid} 尚未开通{APP_NAME}，请联系管理员", 401)
    return u

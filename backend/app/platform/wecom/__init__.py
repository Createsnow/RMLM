"""企业微信适配层统一门面（各子功能已拆分为独立文件，零循环依赖）。

子模块：
- constants.py : 常量与 WeComError
- client.py    : 纯 HTTP 协议客户端 WeComClient
- auth.py      : 企微 OAuth 网页授权登录
- jssdk.py     : 企微 JS-SDK 企业/应用签名（供前端 ww.register + ww.createTodo 使用）
- push.py      : 纯通知企微消息卡片推送 + 需处理待办企微原生「待办」草稿/绑定/销项同步
- recon_card.py: 对账差异消息卡网页配置、时段顺延与定时汇总推送
- policy.py    : 统一企微消息卡总控策略（实时业务待办 / 即时通知 / ERP 异常 / 台账预警 / 运维告警）
- scope.py     : 同步范围（部门节点）读写
- cache.py     : 部门/成员拉取与缓存表写入
- sync.py      : 部门树/节点增量同步与已开通账号核对
- directory.py : 目录查询、状态与点选开通账号
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from ..hooks import check_offboard_blockers as offboard_blockers
from ..hooks import format_offboard_blockers as blockers_text
from . import auth as _auth
from . import jssdk as _jssdk
from . import policy as _policy
from . import push as _push
from . import recon_card as _recon_card
from . import sync as _sync
from .cache import CachedDept, extract_emp_no, load_depts_cache
from .client import WeComClient, make_client
from .constants import (
    ACTIVE_STATUSES,
    API_FORBIDDEN,
    DEFAULT_EMP_NO_ATTRS,
    DEPT_NOT_FOUND,
    IP_NOT_ALLOWED,
    JOB,
    LARGE_SCOPE_DEPT_LIMIT,
    MAX_TODO_ATTENDEES,
    MAX_TRIES,
    NO_PRIVILEGE,
    SCOPE_CHILDREN_KEY,
    SCOPE_DEPTS_KEY,
    STATUS_ACTIVE,
    STATUS_DISABLED,
    STATUS_QUIT,
    STATUS_UNACTIVATED,
    TOKEN_ERRORS,
    USER_NOT_FOUND,
    WECOM_TODOS_HEADER,
    WeComError,
)
from .directory import directory, link_subordinates, status, suggest_username
from .jssdk import sign_ticket
from .push import (
    KIND_NAMES,
    begin_request_todos,
    bind_wecom_todo,
    build_todo_drafts,
    card_of,
    end_request_todos,
    fallback_push_todos,
    install_push_hook,
    install_request_todo_hook,
    is_wecom_request,
    link_of,
    mark_pending,
    mark_todo_closing,
    partition_todo_drafts,
    todo_content_of,
)
from .policy import (
    classify_todo as classify_wecom_todo,
    clear_suppressed_queue as clear_card_policy_queue,
    full_status as card_policy_status,
    get_policy as card_policy_config,
    preview_channel_digest as preview_card_policy_digest,
    save_full_policy as save_card_policy,
)
from .recon_card import (
    get_config as recon_card_config,
    is_recon_diff_todo,
    preview_digest as preview_recon_card_digest,
    save_config as save_recon_card_config,
    status as recon_card_status,
)
from .scope import save_sync_scope, sync_scope

public_base = _auth.public_base


async def login_url(next_path: str, request_base: str = "") -> dict:
    return await _auth.login_url(next_path, request_base, client_factory=make_client)


async def login_by_code(db: AsyncSession, code: str):
    return await _auth.login_by_code(db, code, client_factory=make_client)


async def jssdk_signature(url: str, *, kind: str = "both") -> dict:
    return await _jssdk.jssdk_signature(url, kind=kind, client_factory=make_client)


async def push_pending(db: AsyncSession, ids: list[int] | None = None, client: WeComClient | None = None) -> dict:
    return await _push.push_pending(db, ids=ids, client=client, client_factory=make_client)


async def close_pending_todos(db: AsyncSession, ids: list[int] | None = None, client: WeComClient | None = None) -> dict:
    return await _push.close_pending_todos(db, ids=ids, client=client, client_factory=make_client)


async def retry_pending(db: AsyncSession) -> dict | None:
    return await _push.retry_pending(db, client_factory=make_client)


async def flush_deferred_recon_cards(db: AsyncSession, client: WeComClient | None = None) -> dict:
    return await _recon_card.flush_deferred(db, client=client, client_factory=make_client)


async def send_recon_card_digest(
    db: AsyncSession,
    *,
    force: bool = False,
    draft_config: dict | None = None,
    confirm_token: str | None = None,
    client: WeComClient | None = None,
) -> dict | None:
    return await _recon_card.send_digest(
        db,
        force=force,
        draft_config=draft_config,
        confirm_token=confirm_token,
        client=client,
        client_factory=make_client,
    )


async def run_recon_card_jobs(db: AsyncSession) -> dict | None:
    return await _recon_card.run_scheduled_jobs(db, client_factory=make_client)


async def flush_deferred_policy_cards(db: AsyncSession, client: WeComClient | None = None) -> dict:
    return await _policy.flush_deferred(db, client=client, client_factory=make_client)


async def send_card_policy_digest(
    db: AsyncSession,
    channel: str,
    *,
    force: bool = False,
    draft_config: dict | None = None,
    confirm_token: str | None = None,
    client: WeComClient | None = None,
) -> dict | None:
    return await _policy.send_channel_digest(
        db,
        channel,
        force=force,
        draft_config=draft_config,
        confirm_token=confirm_token,
        client=client,
        client_factory=make_client,
    )


async def run_card_policy_jobs(db: AsyncSession) -> dict | None:
    return await _policy.run_scheduled_jobs(db, client_factory=make_client)


async def sync_depts(db: AsyncSession, client: WeComClient | None = None) -> dict:
    return await _sync.sync_depts(db, client=client, client_factory=make_client)


async def sync_contacts(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    dept_ids: list[int] | None = None,
    include_children: bool | None = None,
    only_bound_users: bool = False,
    force: bool = False,
    is_daily: bool = False,
) -> dict:
    return await _sync.sync_contacts(
        db,
        client=client,
        dept_ids=dept_ids,
        include_children=include_children,
        only_bound_users=only_bound_users,
        force=force,
        is_daily=is_daily,
        client_factory=make_client,
    )


async def run_sync(
    db: AsyncSession,
    client: WeComClient | None = None,
    *,
    scope_revision: str | None = None,
    dept_ids: list[int] | None = None,
    include_children: bool | None = None,
    only_bound_users: bool = False,
    force: bool = False,
    is_daily: bool = False,
) -> dict:
    return await _sync.run_sync(
        db,
        scope_revision=scope_revision,
        client=client,
        dept_ids=dept_ids,
        include_children=include_children,
        only_bound_users=only_bound_users,
        force=force,
        is_daily=is_daily,
        client_factory=make_client,
    )


async def daily_sync(db: AsyncSession) -> dict | None:
    return await _sync.daily_sync(db, client_factory=make_client)


__all__ = [
    "ACTIVE_STATUSES",
    "API_FORBIDDEN",
    "CachedDept",
    "DEFAULT_EMP_NO_ATTRS",
    "DEPT_NOT_FOUND",
    "IP_NOT_ALLOWED",
    "JOB",
    "KIND_NAMES",
    "LARGE_SCOPE_DEPT_LIMIT",
    "MAX_TODO_ATTENDEES",
    "MAX_TRIES",
    "NO_PRIVILEGE",
    "SCOPE_CHILDREN_KEY",
    "SCOPE_DEPTS_KEY",
    "STATUS_ACTIVE",
    "STATUS_DISABLED",
    "STATUS_QUIT",
    "STATUS_UNACTIVATED",
    "TOKEN_ERRORS",
    "USER_NOT_FOUND",
    "WECOM_TODOS_HEADER",
    "WeComClient",
    "WeComError",
    "begin_request_todos",
    "bind_wecom_todo",
    "blockers_text",
    "build_todo_drafts",
    "card_of",
    "card_policy_config",
    "card_policy_status",
    "classify_wecom_todo",
    "clear_card_policy_queue",
    "close_pending_todos",
    "daily_sync",
    "directory",
    "end_request_todos",
    "extract_emp_no",
    "fallback_push_todos",
    "flush_deferred_policy_cards",
    "flush_deferred_recon_cards",
    "install_push_hook",
    "install_request_todo_hook",
    "is_recon_diff_todo",
    "is_wecom_request",
    "jssdk_signature",
    "link_of",
    "link_subordinates",
    "load_depts_cache",
    "login_by_code",
    "login_url",
    "make_client",
    "mark_pending",
    "mark_todo_closing",
    "offboard_blockers",
    "partition_todo_drafts",
    "preview_card_policy_digest",
    "preview_recon_card_digest",
    "public_base",
    "push_pending",
    "recon_card_config",
    "recon_card_status",
    "retry_pending",
    "run_card_policy_jobs",
    "run_recon_card_jobs",
    "run_sync",
    "save_card_policy",
    "save_recon_card_config",
    "save_sync_scope",
    "send_card_policy_digest",
    "send_recon_card_digest",
    "sign_ticket",
    "status",
    "suggest_username",
    "sync_contacts",
    "sync_depts",
    "sync_scope",
    "todo_content_of",
]

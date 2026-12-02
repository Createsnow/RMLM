"""独立业务策略层（角色与汇报链、组织可见范围、审批与代理路由）。"""
from .approval import active_delegates, default_approver, validate_delegate
from .org_scope import can_view_line, visible_user_ids
from .roles import (
    ALL_SCOPE_ROLES,
    ROLES,
    ancestors,
    descendants,
    direct_reports,
    has_role,
    is_admin,
    is_manager,
    proxy_check,
    require_role,
    same_group,
)

__all__ = [
    "ALL_SCOPE_ROLES",
    "ROLES",
    "active_delegates",
    "ancestors",
    "can_view_line",
    "default_approver",
    "descendants",
    "direct_reports",
    "has_role",
    "is_admin",
    "is_manager",
    "proxy_check",
    "require_role",
    "same_group",
    "validate_delegate",
    "visible_user_ids",
]

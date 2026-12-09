"""独立业务策略层（岗位与原子权限点、汇报链、组织可见范围、审批与代理路由）。"""
from .approval import active_delegates, default_approver, validate_delegate
from .org_scope import can_view_line, visible_user_ids
from .permissions import ALL_PERMISSIONS, PERMISSIONS, ROLE_DESC, ROLE_PERMS, ROLES, role_perms, roles_with_perm
from .roles import (
    ALL_SCOPE_ROLES,
    admin_bypasses_sod,
    ancestors,
    descendants,
    direct_reports,
    has_perm,
    has_role,
    is_admin,
    is_manager,
    proxy_check,
    require_perm,
    require_role,
    same_group,
    user_perms,
)

__all__ = [
    "ALL_PERMISSIONS",
    "ALL_SCOPE_ROLES",
    "PERMISSIONS",
    "ROLE_DESC",
    "ROLE_PERMS",
    "ROLES",
    "active_delegates",
    "admin_bypasses_sod",
    "ancestors",
    "can_view_line",
    "default_approver",
    "descendants",
    "direct_reports",
    "has_perm",
    "has_role",
    "is_admin",
    "is_manager",
    "proxy_check",
    "require_perm",
    "require_role",
    "role_perms",
    "roles_with_perm",
    "same_group",
    "user_perms",
    "validate_delegate",
    "visible_user_ids",
]

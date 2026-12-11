"""岗位（角色）判定、权限点校验、汇报链查询与代登校验（最底层权限原语，无上层业务依赖）。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.errors import forbid
from ...db.models import User
from .permissions import ALL_PERMISSIONS, PERMISSIONS, ROLE_DESC, ROLE_PERMS, ROLES, role_perms, roles_with_perm

# 可查看业务范围内全部台账的岗位（其中管理员、关账复核员等按原子权限点另行区分读写权限）
ALL_SCOPE_ROLES = {
    "APPROVER",
    "KEEPER",
    "RECON",
    "FINANCE",
    "MANAGER",
    "ADMIN",
}


def is_admin(user: User) -> bool:
    return "ADMIN" in user.role_set


def admin_bypasses_sod(user: User) -> bool:
    """职责分离（SoD）豁免判定：开发/测试模式（RMLM_STRICT_SOD=0）下管理员可单账号联调；
    生产严格内控（RMLM_STRICT_SOD=1）开启后，管理员同样受单据级职责分离约束。"""
    return is_admin(user) and not settings.strict_sod


def user_perms(user: User) -> set[str]:
    """计算用户通过所绑定岗位获得的全部原子权限点集合。"""
    if is_admin(user):
        return set(ALL_PERMISSIONS)
    out: set[str] = set()
    for r in user.role_set:
        out |= ROLE_PERMS.get(r, frozenset())
    return out


def has_perm(user: User, *perms: str) -> bool:
    """用户是否具备任一指定原子权限点（按岗定责统一入口）。"""
    if is_admin(user):
        return True
    owned = user_perms(user)
    return bool(owned & set(perms))


def require_perm(user: User, *perms: str, msg: str | None = None) -> None:
    """要求用户具备任一指定原子权限点，否则返回 403 并明确提示具备该权限的岗位。"""
    if has_perm(user, *perms):
        return
    if msg:
        raise forbid(msg)
    role_codes = [r for r in roles_with_perm(*perms) if r != "ADMIN"] or ["ADMIN"]
    names = "、".join(ROLES[r] for r in role_codes if r in ROLES)
    raise forbid(f"仅{names}可执行此操作")


def has_role(user: User, *roles: str) -> bool:
    """系统管理员具备所有岗位功能权限。"""
    return is_admin(user) or bool(user.role_set & set(roles))


def require_role(user: User, *roles: str) -> None:
    if not has_role(user, *roles):
        names = "、".join(ROLES[r] for r in roles)
        raise forbid(f"仅{names}可执行此操作")


async def direct_reports(db: AsyncSession, uid: int) -> list[User]:
    return list((await db.scalars(select(User).where(User.manager_id == uid, User.active.is_(True)))).all())


async def descendants(db: AsyncSession, uid: int) -> set[int]:
    result: set[int] = set()
    frontier = [uid]
    while frontier:
        ids = list((await db.scalars(select(User.id).where(User.manager_id.in_(frontier)))).all())
        ids = [i for i in ids if i not in result]
        result.update(ids)
        frontier = ids
    return result


async def ancestors(db: AsyncSession, user: User) -> list[User]:
    chain, seen = [], {user.id}
    cur = user.manager_id
    while cur and cur not in seen:
        u = await db.get(User, cur)
        if not u:
            break
        chain.append(u)
        seen.add(cur)
        cur = u.manager_id
    return chain


async def is_manager(db: AsyncSession, user: User) -> bool:
    return bool(await db.scalar(select(User.id).where(User.manager_id == user.id).limit(1)))


def same_group(a: User, b: User) -> bool:
    return a.manager_id is not None and a.manager_id == b.manager_id


def proxy_check(db: AsyncSession, op: User, holder: User) -> bool:
    """代登校验。返回 True 表示本次为代登（需留痕并通知持有人）。

    代登范围：同组成员、持有人的直属上级、具备代录权限的岗位（领料专员）。
    """
    if op.id == holder.id:
        return False
    if holder.manager_id == op.id or same_group(op, holder) or has_perm(op, "proxy:operate"):
        return True
    raise forbid("只能操作本人持有的物料；代录仅限同组成员、直属上级或领料专员")


__all__ = [
    "ALL_PERMISSIONS",
    "ALL_SCOPE_ROLES",
    "PERMISSIONS",
    "ROLE_DESC",
    "ROLE_PERMS",
    "ROLES",
    "admin_bypasses_sod",
    "ancestors",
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
]

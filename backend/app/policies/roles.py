"""角色定义、汇报链查询与代登校验（最底层权限原语，无上层业务依赖）。"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import forbid
from ..models import User

ROLES = {
    "USER": "使用人",
    "KEEPER": "领料专员",
    "WAREHOUSE": "仓库",
    "FINANCE": "财务",
    "ADMIN": "系统管理员",
    "DEPT_HEAD": "部门负责人",
    "VP": "研发副总",
    "PROJECT_VIEW": "项目视图",
}

# 可查看业务范围内全部台账的角色（其中项目视图、财务为只读，写权限另行判断）
ALL_SCOPE_ROLES = {"DEPT_HEAD", "VP", "KEEPER", "FINANCE", "ADMIN", "PROJECT_VIEW", "WAREHOUSE"}


def is_admin(user: User) -> bool:
    return "ADMIN" in user.role_set


def has_role(user: User, *roles: str) -> bool:
    """系统管理员具备所有角色功能权限。"""
    return is_admin(user) or bool(user.role_set & set(roles))


def require_role(user: User, *roles: str) -> None:
    if not has_role(user, *roles):
        names = "、".join(ROLES[r] for r in roles)
        raise forbid(f"仅{names}可执行此操作")


def direct_reports(db: Session, uid: int) -> list[User]:
    return list(db.scalars(select(User).where(User.manager_id == uid, User.active.is_(True))))


def descendants(db: Session, uid: int) -> set[int]:
    result: set[int] = set()
    frontier = [uid]
    while frontier:
        ids = list(db.scalars(select(User.id).where(User.manager_id.in_(frontier))))
        ids = [i for i in ids if i not in result]
        result.update(ids)
        frontier = ids
    return result


def ancestors(db: Session, user: User) -> list[User]:
    chain, seen = [], {user.id}
    cur = user.manager_id
    while cur and cur not in seen:
        u = db.get(User, cur)
        if not u:
            break
        chain.append(u)
        seen.add(cur)
        cur = u.manager_id
    return chain


def is_manager(db: Session, user: User) -> bool:
    return bool(db.scalar(select(User.id).where(User.manager_id == user.id).limit(1)))


def same_group(a: User, b: User) -> bool:
    return a.manager_id is not None and a.manager_id == b.manager_id


def proxy_check(db: Session, op: User, holder: User) -> bool:
    """代登校验。返回 True 表示本次为代登（需留痕并通知持有人）。

    代登范围：同组成员、持有人的直属上级、领料专员。
    """
    if op.id == holder.id:
        return False
    if holder.manager_id == op.id or same_group(op, holder) or has_role(op, "KEEPER"):
        return True
    raise forbid("只能操作本人持有的物料；代录仅限同组成员、直属上级或领料专员")

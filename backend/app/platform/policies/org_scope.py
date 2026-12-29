"""组织与数据可见范围策略（分层 / 分级权限扩展位）。

现行默认口径：
- ALL_SCOPE_ROLES 角色可看全部台账；
- 其他人员可看本人 + 本组同级只读 + 下属逐级。
后续按组织层级 / 部门分级授权时，仅需在本文件扩展策略，无需修改各业务域。
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...db.models import LedgerLine, User
from .roles import ALL_SCOPE_ROLES, descendants, has_role


async def visible_user_ids(db: AsyncSession, user: User) -> set[int] | None:
    """None 表示全部可见；否则为可见的人员集合（本人 + 本组同级只读 + 下属逐级）。"""
    if user.clearance_only:
        return {user.id}
    if has_role(user, *ALL_SCOPE_ROLES):
        return None
    ids = {user.id} | await descendants(db, user.id)
    if user.manager_id:
        ids |= set((await db.scalars(select(User.id).where(User.manager_id == user.manager_id))).all())
    return ids


async def can_view_line(db: AsyncSession, user: User, line: LedgerLine) -> bool:
    ids = await visible_user_ids(db, user)
    return ids is None or line.holder_id in ids or line.user_id in ids

"""按当前账号与企微绑定核对授权，历史记录不因停用或离职而改写。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...db.models import User
from ..common import pending_bindings


async def eligible_ids(db: AsyncSession) -> set[int]:
    pending, _ = await pending_bindings(db)
    rows = await db.execute(select(User.id, User.wecom_userid).where(User.active.is_(True)))
    return {uid for uid, wx in rows if not wx or pending.get(uid) != wx}


async def is_clearing(db: AsyncSession, user: User) -> bool:
    if not user.wecom_userid:
        return False
    pending, _ = await pending_bindings(db)
    return pending.get(user.id) == user.wecom_userid

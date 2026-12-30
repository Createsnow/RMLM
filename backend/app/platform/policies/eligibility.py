"""按当前账号与企微绑定核对授权，历史记录不因停用或离职而改写。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...db.models import User
from ..common import pending_bindings, requires_clearance


async def eligible_ids(db: AsyncSession) -> set[int]:
    pending = await pending_bindings(db)
    rows = await db.execute(select(User.id, User.wecom_userid).where(User.active.is_(True)))
    return {uid for uid, wx in rows if not requires_clearance(pending, uid, wx)}


async def is_clearing(db: AsyncSession, user: User) -> bool:
    if not user.wecom_userid:
        return False
    return requires_clearance(await pending_bindings(db), user.id, user.wecom_userid)

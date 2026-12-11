"""公共 API 依赖与查询辅助函数。"""
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import not_found
from ..core.security import current_user
from ..db import get_db


async def get_or_404(db: AsyncSession, model, obj_id: int, label: str = "记录"):
    obj = await db.get(model, obj_id)
    if obj is None:
        raise not_found(label)
    return obj


__all__ = ["current_user", "get_db", "get_or_404"]

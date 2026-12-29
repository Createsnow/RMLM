"""公共 API 依赖与查询辅助函数。"""
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import forbid, not_found
from ..core.security import current_user as authenticate
from ..db import get_db
from ..db.models import User
from ..platform.policies.eligibility import is_clearing


# 以已匹配的路由模板判定，不使用用户可控的 URL 前缀。各业务接口仍校验对象归属。
_CLEARANCE_ROUTES = {
    "GET": {
        "/api/auth/me", "/api/todos", "/api/todos/count", "/api/reports/dashboard",
        "/api/requisitions", "/api/requisitions/{rid}", "/api/lines", "/api/lines/{lid}",
        "/api/lines/by-code/{code}", "/api/scan/{code:path}", "/api/wms/barcodes/{code}",
        "/api/transfers/{eid}", "/api/dicts", "/api/locations", "/api/photos/{pid}",
        "/api/user-options", "/api/wecom/jssdk/signature",
    },
    "POST": {
        "/api/auth/password", "/api/todos/{tid}/read", "/api/photos",
        "/api/requisitions/{rid}/cancel", "/api/lines/{lid}/sign", "/api/lines/batch-sign",
        "/api/lines/{lid}/return", "/api/lines/{lid}/transfer",
        "/api/lines/batch-destination",
        "/api/transfers/{eid}/cancel", "/api/transfers/{eid}/decide",
    },
}


async def current_user(request: Request, user: User = Depends(authenticate),
                       db: AsyncSession = Depends(get_db)) -> User:
    user.clearance_only = await is_clearing(db, user)
    if user.clearance_only:
        route = request.scope["route"].path
        if route not in _CLEARANCE_ROUTES.get(request.method, ()):
            raise forbid("离职待清零，仅可处理本人的未结事项")
        if route == "/api/requisitions" and request.query_params.get("scope", "mine") != "mine":
            raise forbid("清零期间仅可查看本人申请")
    return user


async def get_or_404(db: AsyncSession, model, obj_id: int, label: str = "记录"):
    obj = await db.get(model, obj_id)
    if obj is None:
        raise not_found(label)
    return obj


__all__ = ["current_user", "get_db", "get_or_404"]

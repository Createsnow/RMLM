"""健康检查与就绪探针路由。"""
import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .. import db as dbmod

log = logging.getLogger("rmlm")
router = APIRouter()


@router.get("/api/health")
async def health():
    return {"ok": True}


@router.get("/health/live", include_in_schema=False)
async def health_live():
    return {"status": "UP"}


@router.get("/health/ready", include_in_schema=False)
async def health_ready():
    try:
        async with dbmod.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        log.warning("health/ready: 数据库连接失败", exc_info=True)
        return JSONResponse({"status": "DOWN", "db": "DOWN"}, status_code=503)
    return {"status": "UP", "db": "UP"}

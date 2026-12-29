"""启动时初始化默认字典和管理员账号。"""
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import DEFAULT_ADMIN_PASSWORD, settings
from ..core.dicts import SEED
from ..core.security import hash_password_async, verify_password_async
from . import SessionLocal
from .models import DictItem, User

log = logging.getLogger("rmlm")


async def _seed_admin(db: AsyncSession) -> None:
    """空库创建管理员。已有账号时仅在显式开启同步后更新指定管理员的密码。"""
    password = settings.admin_password
    if settings.admin_password_sync and (
        password == DEFAULT_ADMIN_PASSWORD or not password.strip() or len(password) < 8 or len(password.encode()) > 72
    ):
        raise RuntimeError("开启 RMLM_ADMIN_PASSWORD_SYNC 时，RMLM_ADMIN_PASSWORD 必须是非默认密码，"
                           "至少 8 个字符，UTF-8 编码后最多 72 字节")

    if await db.scalar(select(User.id).limit(1)) is None:
        db.add(User(username=settings.admin_username, name="系统管理员", roles="ADMIN,USER",
                    password_hash=await hash_password_async(password)))
        return
    if not settings.admin_password_sync:
        return

    user = await db.scalar(select(User).where(User.username == settings.admin_username).with_for_update())
    # MySQL 的用户名比较可能忽略大小写，写入前再精确核对。
    if not user or user.username != settings.admin_username or not user.active or "ADMIN" not in user.role_set:
        log.warning("已跳过管理员密码同步，RMLM_ADMIN_USER 未精确匹配到已启用的管理员")
        return
    if not await verify_password_async(password, user.password_hash):
        user.password_hash = await hash_password_async(password)
        user.token_version = (user.token_version or 0) + 1


async def seed_initial_data() -> None:
    """补齐缺少的默认字典项，按配置初始化管理员或同步其密码。"""
    async with SessionLocal() as db:
        for dtype, items in SEED.items():
            have = set((await db.scalars(select(DictItem.code).where(DictItem.dict_type == dtype))).all())
            for i, (code, name, meaning) in enumerate(items):
                if code not in have:
                    db.add(DictItem(dict_type=dtype, code=code, name=name, meaning=meaning or None, sort=i))
        await _seed_admin(db)
        await db.commit()

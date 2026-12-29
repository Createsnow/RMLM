"""数据库启动基础种子数据与历史角色编码平滑归一化。"""
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import DEFAULT_ADMIN_PASSWORD, settings
from ..core.dicts import SEED
from ..core.security import hash_password_async, verify_password_async
from . import SessionLocal
from .models import DictItem, SysSetting, User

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
    """幂等写入默认数据字典、初始管理员账号与存量角色编码平滑归一化标记。"""
    async with SessionLocal() as db:
        for dtype, items in SEED.items():
            have = set((await db.scalars(select(DictItem.code).where(DictItem.dict_type == dtype))).all())
            for i, (code, name, meaning) in enumerate(items):
                if code not in have:
                    db.add(DictItem(dict_type=dtype, code=code, name=name, meaning=meaning or None, sort=i))
        await _seed_admin(db)
        if not await db.get(SysSetting, "migrated_role_reorg_v2"):
            legacy_keeper = {"WAREHOUSE", "RECON"}
            legacy_approver = {"MANAGER", "DEPT_HEAD", "VP"}
            legacy_drop = {"PROJECT_VIEW"}
            for u in (await db.scalars(select(User))).all():
                rs = set(u.role_set)
                changed = False
                if rs & legacy_keeper:
                    rs = (rs - legacy_keeper) | {"KEEPER"}
                    changed = True
                if rs & legacy_approver:
                    rs = (rs - legacy_approver) | {"APPROVER"}
                    changed = True
                if rs & legacy_drop:
                    rs = rs - legacy_drop
                    changed = True
                if changed:
                    rs.add("USER")
                    u.roles = ",".join(sorted(rs))
            db.add(SysSetting(key="migrated_role_reorg_v2", value="1"))
        if not await db.get(SysSetting, "migrated_dict_unify_tl_v1"):
            for dtype, code, name, meaning in (
                ("DOC_TYPE", "TL", "退库单", "QTRK 其他入库单（退库与报废统一开具）"),
                ("DEST", "D05", "报废退库", "整件报废退回仓库，统一开具退库单（其他入库单）核销；残料按损耗清零"),
                ("DEST", "D06", "良品退库", "完好物料退回仓库，开具退库单（其他入库单）核销；扣减结存"),
                ("LINE_STATUS", "S6", "待退库核销", "已登记退库或报废退库，但未核销退库单（其他入库单）"),
            ):
                item = await db.scalar(select(DictItem).where(DictItem.dict_type == dtype, DictItem.code == code))
                if item:
                    item.name = name
                    item.meaning = meaning
            for obsolete_code in ("BF", "TZ"):
                ob = await db.scalar(select(DictItem).where(DictItem.dict_type == "DOC_TYPE", DictItem.code == obsolete_code))
                if ob:
                    ob.active = False
            db.add(SysSetting(key="migrated_dict_unify_tl_v1", value="1"))
        await db.commit()

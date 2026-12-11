"""数据库启动基础种子数据与历史角色编码平滑归一化。"""
from sqlalchemy import select

from ..core.config import settings
from ..core.dicts import SEED
from ..core.security import hash_password_async
from . import SessionLocal
from .models import DictItem, SysSetting, User


async def seed_initial_data() -> None:
    """幂等写入默认数据字典、初始管理员账号与存量角色编码平滑归一化标记。"""
    async with SessionLocal() as db:
        for dtype, items in SEED.items():
            have = set((await db.scalars(select(DictItem.code).where(DictItem.dict_type == dtype))).all())
            for i, (code, name, meaning) in enumerate(items):
                if code not in have:
                    db.add(DictItem(dict_type=dtype, code=code, name=name, meaning=meaning or None, sort=i))
        if not await db.scalar(select(User.id).limit(1)):
            db.add(
                User(
                    username=settings.admin_username,
                    name="系统管理员",
                    roles="ADMIN,USER",
                    password_hash=await hash_password_async(settings.admin_password),
                )
            )
        if not await db.get(SysSetting, "migrated_role_split_recon_v1"):
            for u in (await db.scalars(select(User).where(User.roles.like("%KEEPER%")))).all():
                if "KEEPER" in u.role_set and "RECON" not in u.role_set:
                    u.roles = ",".join(sorted(u.role_set | {"RECON"}))
            db.add(SysSetting(key="migrated_role_split_recon_v1", value="1"))
        if not await db.get(SysSetting, "migrated_role_merge_warehouse_v1"):
            for u in (await db.scalars(select(User).where(User.roles.like("%WAREHOUSE%")))).all():
                if "WAREHOUSE" in u.role_set:
                    u.roles = ",".join(sorted((u.role_set - {"WAREHOUSE"}) | {"KEEPER"}))
            db.add(SysSetting(key="migrated_role_merge_warehouse_v1", value="1"))
        if not await db.get(SysSetting, "migrated_role_simplify_manager_v1"):
            legacy_mgr = {"DEPT_HEAD", "VP"}
            legacy_all = legacy_mgr | {"PROJECT_VIEW"}
            for u in (await db.scalars(select(User))).all():
                if u.role_set & legacy_all:
                    roles = u.role_set - legacy_all
                    if u.role_set & legacy_mgr:
                        roles.add("MANAGER")
                    roles.add("USER")
                    u.roles = ",".join(sorted(roles))
            db.add(SysSetting(key="migrated_role_simplify_manager_v1", value="1"))
        await db.commit()

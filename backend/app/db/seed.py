"""数据库启动基础种子数据与历史角色编码平滑归一化。"""
from sqlalchemy import select

from ..core.config import settings
from ..core.dicts import SEED
from ..core.security import hash_password
from . import SessionLocal
from .models import DictItem, SysSetting, User


def seed_initial_data() -> None:
    """幂等写入默认数据字典、初始管理员账号与存量角色编码平滑归一化标记。"""
    with SessionLocal() as db:
        for dtype, items in SEED.items():
            have = set(db.scalars(select(DictItem.code).where(DictItem.dict_type == dtype)))
            for i, (code, name, meaning) in enumerate(items):
                if code not in have:
                    db.add(DictItem(dict_type=dtype, code=code, name=name, meaning=meaning or None, sort=i))
        if not db.scalar(select(User.id).limit(1)):
            db.add(
                User(
                    username=settings.admin_username,
                    name="系统管理员",
                    roles="ADMIN,USER",
                    password_hash=hash_password(settings.admin_password),
                )
            )
        if not db.get(SysSetting, "migrated_role_split_recon_v1"):
            for u in db.scalars(select(User).where(User.roles.like("%KEEPER%"))):
                if "KEEPER" in u.role_set and "RECON" not in u.role_set:
                    u.roles = ",".join(sorted(u.role_set | {"RECON"}))
            db.add(SysSetting(key="migrated_role_split_recon_v1", value="1"))
        if not db.get(SysSetting, "migrated_role_merge_warehouse_v1"):
            for u in db.scalars(select(User).where(User.roles.like("%WAREHOUSE%"))):
                if "WAREHOUSE" in u.role_set:
                    u.roles = ",".join(sorted((u.role_set - {"WAREHOUSE"}) | {"KEEPER"}))
            db.add(SysSetting(key="migrated_role_merge_warehouse_v1", value="1"))
        if not db.get(SysSetting, "migrated_role_simplify_manager_v1"):
            legacy_mgr = {"DEPT_HEAD", "VP"}
            legacy_all = legacy_mgr | {"PROJECT_VIEW"}
            for u in db.scalars(select(User)):
                if u.role_set & legacy_all:
                    roles = u.role_set - legacy_all
                    if u.role_set & legacy_mgr:
                        roles.add("MANAGER")
                    roles.add("USER")
                    u.roles = ",".join(sorted(roles))
            db.add(SysSetting(key="migrated_role_simplify_manager_v1", value="1"))
        db.commit()

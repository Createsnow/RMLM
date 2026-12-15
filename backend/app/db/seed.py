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

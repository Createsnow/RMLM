"""公共接口输出序列化原语（零业务模块依赖）。"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.errors import BizError, not_found
from ..db.models import Photo, User
from ..platform.policies import ROLES, is_manager, user_perms


def s(v):
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ") if hasattr(v, "hour") else v.isoformat()
    return v


async def user_out(u: User | None, db: AsyncSession | None = None) -> dict | None:
    if u is None:
        return None
    d = {
        "id": u.id, "username": u.username, "name": u.name, "title": u.title, "emp_no": u.emp_no,
        "manager_id": u.manager_id, "roles": sorted(u.role_set), "perms": sorted(user_perms(u)),
        "strict_sod": settings.strict_sod, "active": u.active, "frozen": u.frozen,
        "clearance_only": u.clearance_only,
        "wecom_userid": u.wecom_userid,
    }
    if db is not None:
        mgr = await db.get(User, u.manager_id) if u.manager_id else None
        d["manager_name"] = mgr.name if mgr else None
        d["is_manager"] = not u.clearance_only and await is_manager(db, u)
        d["role_names"] = [ROLES.get(r, r) for r in sorted(u.role_set)]
    return d


async def users_out(users: list[User], db: AsyncSession) -> list[dict]:
    """批量序列化用户列表，避免 N×2 次直属上级与主管判定查询。"""
    if not users:
        return []
    uids = [u.id for u in users]
    mgr_ids = {u.manager_id for u in users if u.manager_id}
    mgr_names = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(mgr_ids)))).all())
        if mgr_ids else {}
    )
    manager_id_set = set(
        (await db.scalars(select(User.manager_id).where(User.manager_id.in_(uids)).distinct())).all()
    )
    out = []
    for u in users:
        roles_sorted = sorted(u.role_set)
        out.append({
            "id": u.id, "username": u.username, "name": u.name, "title": u.title, "emp_no": u.emp_no,
            "manager_id": u.manager_id, "roles": roles_sorted, "perms": sorted(user_perms(u)),
            "strict_sod": settings.strict_sod, "active": u.active, "frozen": u.frozen,
            "wecom_userid": u.wecom_userid,
            "manager_name": mgr_names.get(u.manager_id) if u.manager_id else None,
            "is_manager": u.id in manager_id_set,
            "role_names": [ROLES.get(r, r) for r in roles_sorted],
        })
    return out


async def check_photos(db: AsyncSession, ids, user: User) -> list[int]:
    """登记时引用的照片必须存在，且是本人上传的（代登时是代登人自己拍的）：不能拿别人的照片当证据。"""
    ids = [int(i) for i in (ids or [])]
    for i in ids:
        p = await db.get(Photo, i)
        if not p:
            raise BizError("照片不存在，请重新上传")
        if p.uploader_id != user.id:
            raise BizError("只能使用本人上传的照片，请重新拍照")
    return ids


async def get_or_404(db: AsyncSession, model, ident, what: str = "记录"):
    obj = await db.get(model, ident)
    if obj is None:
        raise not_found(what)
    return obj

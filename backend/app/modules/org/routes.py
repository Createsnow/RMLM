"""账号与组织模块路由：登录、岗位权限、用户管理、团队解冻、代理审核、企微通讯录管理。"""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Body, Depends, Request
from pydantic import BaseModel
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s, user_out, users_out
from ...core import clock
from ...core.config import settings
from ...core.errors import BizError, forbid
from ...core.security import (
    default_initial_password,
    hash_password_async,
    make_token,
    verify_password_async,
)
from ...db.models import (
    Delegate,
    DocAlloc,
    DocRecon,
    ErpDoc,
    Event,
    HistoryLine,
    LedgerLine,
    Todo,
    Photo,
    Requisition,
    User,
    WeComMember,
)
from ...platform import wecom
from ...platform.common import D, close_todos, delete_user_todos, kv_list, kv_set, notify
from ...platform.policies.approval import ApprovalRoster, override_key
from ...platform.hooks import build_clearance_report, emit_assignment_changed, emit_manager_changed
from ...platform.policies.eligibility import eligible_ids, is_clearing
from ...platform.policies import (
    PERMISSIONS,
    ROLE_DESC,
    ROLES,
    admin_bypasses_sod,
    ancestors,
    descendants,
    has_perm,
    has_role,
    is_admin,
    require_perm,
    role_perms,
    validate_delegate,
)
from ...platform.queries import dict_changes_store, list_period_closes, managed_recon_doc_ids, pending_issue_request_ids
from ...platform.wecom.availability import member_stale
from ...platform.wecom.client import is_single_userid
from ...schemas import ActiveIn, BatchIdsIn
from .services.provision import provision_members, validate_directory_pick

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ 登录
class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/auth/login")
async def login(body: LoginIn, db: AsyncSession = Depends(get_db)):
    u = await db.scalar(select(User).where(User.username == body.username.strip()))
    if not u or not u.active or not await verify_password_async(body.password, u.password_hash):
        raise BizError("账号或密码错误", 401)
    u.clearance_only = await is_clearing(db, u)
    return {"token": make_token(u, "pw"), "user": await user_out(u, db)}


@router.get("/auth/config")
async def auth_config():
    return {"wecom": settings.wecom_enabled, "wms": settings.wms_enabled}


@router.get("/auth/wecom/url")
async def wecom_login_url(request: Request, next: str = "/"):
    return await wecom.login_url(next, str(request.base_url))


class WecomLoginIn(BaseModel):
    code: str


@router.post("/auth/wecom")
async def wecom_login(body: WecomLoginIn, db: AsyncSession = Depends(get_db)):
    u = await wecom.login_by_code(db, body.code.strip())
    u.clearance_only = await is_clearing(db, u)
    return {"token": make_token(u, "wx"), "user": await user_out(u, db)}


@router.get("/auth/me")
async def me(request: Request, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    d = await user_out(user, db)
    if user.clearance_only:
        return {**d, "delegated_by": []}
    delegators = (
        await db.scalars(
            select(User)
            .join(Delegate, Delegate.principal_id == User.id)
            .where(Delegate.agent_id == user.id, Delegate.start_at <= clock.now(), Delegate.end_at > clock.now())
        )
    ).all()
    delegates = (await ApprovalRoster.load(db)).delegates if delegators else {}
    d["delegated_by"] = [p.name for p in dict.fromkeys(delegators) if user.id in delegates.get(p.id, [])]
    return d


class PwIn(BaseModel):
    old: str
    new: str


@router.post("/auth/password")
async def change_password(request: Request, body: PwIn, user: User = Depends(current_user)):
    if not await verify_password_async(body.old, user.password_hash):
        raise BizError("原密码不正确")
    if len(body.new) < 8:
        raise BizError("新密码至少 8 位")
    if body.new == body.old:
        raise BizError("新密码不能与原密码相同")
    user.password_hash = await hash_password_async(body.new)
    user.token_version = (user.token_version or 0) + 1
    token = make_token(user, getattr(request.state, "login_method", None) or "pw")
    request.state.new_token = token
    return {"ok": True, "token": token}


# ------------------------------------------------------------------ 岗位、权限与账号管理
@router.get("/roles")
async def roles(user: User = Depends(current_user)):
    require_perm(user, "sys:users")
    return [
        {"code": k, "name": v, "desc": ROLE_DESC.get(k, ""), "perms": sorted(role_perms(k))}
        for k, v in ROLES.items()
    ]


@router.get("/permissions")
async def permissions(user: User = Depends(current_user)):
    require_perm(user, "sys:users")
    return [{"code": k, "name": v} for k, v in PERMISSIONS.items()]


@router.get("/user-options")
async def user_options(
    purpose: Literal["transfer", "apply", "delegate", "staff"] = "transfer",
    q: str = "", user: User = Depends(current_user), db: AsyncSession = Depends(get_db),
):
    """业务选人只返回必要标识，不能借选人接口读取账号权限和企微资料。"""
    if user.clearance_only and purpose != "transfer":
        raise forbid("清零期间仅可选择转交对象")
    stmt = select(User).where(User.id.in_(await eligible_ids(db)))
    if purpose == "apply":
        require_perm(user, "req:create")
        if not has_perm(user, "proxy:operate"):
            allowed = [User.id == user.id, User.manager_id == user.id]
            if user.manager_id:
                allowed.append(User.manager_id == user.manager_id)
            stmt = stmt.where(or_(*allowed))
    elif purpose == "delegate" and not is_admin(user):
        allowed = [User.id.in_([a.id for a in await ancestors(db, user)])]
        if user.manager_id:
            allowed.append(User.manager_id == user.manager_id)
        stmt = stmt.where(User.id != user.id, or_(*allowed))
    elif purpose == "staff":
        require_perm(user, "sys:users", "recon:view")
    if q.strip():
        term = q.strip()
        stmt = stmt.where(or_(*(col.icontains(term, autoescape=True)
                                for col in (User.name, User.username, User.emp_no))))
    rows = await db.scalars(stmt.order_by(User.name, User.id).limit(100))
    return [{"id": u.id, "name": u.name, "display_ref": f"#{u.id}",
             **({"frozen": u.frozen} if purpose == "apply" else {})} for u in rows]


@router.get("/users")
async def list_users(
    q: str = "",
    include_inactive: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:users")
    stmt = select(User).order_by(User.id)
    if not include_inactive:
        stmt = stmt.where(User.active.is_(True))
    if q:
        stmt = stmt.where(or_(User.name.like(f"%{q}%"), User.username.like(f"%{q}%"), User.emp_no.like(f"%{q}%")))
    rows = list((await db.scalars(stmt)).all())
    return await users_out(rows, db)


@router.post("/users/handover-preview")
async def handover_preview(body: BatchIdsIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """管理端预检。统计岗位责任，个人结存仍单独执行停用卡点。"""
    require_perm(user, "sys:users")
    ids = set(body.ids)
    def open_refs(kind: str, ref: str):
        return select(Todo.ref_id).where(Todo.state == "OPEN", Todo.kind == kind,
            Todo.ref_type == ref, Todo.is_notice.is_(False), Todo.user_id.in_(ids))

    claims = list(await db.scalars(select(Requisition.no).where(
        Requisition.status == "APPROVED", Requisition.issue_claimed_by.in_(ids),
        Requisition.id.in_(pending_issue_request_ids()),
    ).order_by(Requisition.id)))
    approvals = list(await db.scalars(select(Requisition.no).where(
        Requisition.status == "PENDING",
        or_(Requisition.user_id.in_(ids), Requisition.approver_id.in_(ids),
            Requisition.escalated_to_id.in_(ids), Requisition.id.in_(open_refs("APPROVE", "req"))),
    )))
    recon = list(await db.scalars(select(DocRecon.erp_doc_no).where(
        DocRecon.state == "PENDING",
        or_(DocRecon.owner_id.in_(ids), DocRecon.id.in_(open_refs("RECON_CONFIRM", "docrecon"))),
        DocRecon.erp_doc_id.in_(managed_recon_doc_ids()),
    )))
    tasks = await db.execute(select(Todo.kind, Todo.ref_type, Todo.ref_id).where(
        Todo.state == "OPEN", Todo.is_notice.is_(False), Todo.user_id.in_(ids),
        Todo.kind.in_(("REVERSAL_REVIEW", "RECON_CLOSE", "LINE_APPROVE", "DICT_APPROVE", "RETURN_DOC")),
    ).distinct())
    return {"claims": claims, "approvals": approvals, "recon": recon, "tasks": len(tasks.all())}


class UserIn(BaseModel):
    username: str
    name: str
    title: str | None = None
    emp_no: str | None = None
    manager_id: int | None = None
    roles: list[str] = ["USER"]
    password: str | None = None
    active: bool = True
    wecom_userid: str | None = None
    directory_userid: str | None = None


async def _apply_user(db: AsyncSession, u: User, body: UserIn) -> None:
    username = body.username.strip()
    if not username:
        raise BizError("账号不能为空")
    if await db.scalar(select(User.id).where(User.username == username, User.id != (u.id or 0))):
        raise BizError("账号已存在")
    name = body.name.strip()
    if not name:
        raise BizError("姓名不能为空")
    bad = [r for r in body.roles if r not in ROLES]
    if bad:
        raise BizError(f"角色不存在：{bad}")
    role_set = set(body.roles) | {"USER"}
    if body.manager_id:
        mgr = await db.get(User, body.manager_id)
        if not mgr:
            raise BizError("直属上级不存在")
        if body.manager_id != u.manager_id and (not mgr.active or await is_clearing(db, mgr)):
            raise BizError("直属上级已停用或处于离职待清零状态", 409)
        if u.id and (body.manager_id == u.id or body.manager_id in await descendants(db, u.id)):
            raise BizError("直属上级不能是本人或其下属")
    wx = (body.wecom_userid or "").strip() or None
    if wx and not is_single_userid(wx):
        raise BizError("企微账号请填写一位成员的 UserID，不能使用全员标识、空格或多个账号")
    if body.directory_userid is not None:
        await validate_directory_pick(db, u, body.directory_userid, wx, body.emp_no, body.manager_id)
    if wx and await db.scalar(select(User.id).where(User.wecom_userid == wx, User.id != (u.id or 0)).with_for_update()):
        raise BizError(f"企业微信账号 {wx} 已绑定到其他账号")
    u.username = username
    u.name, u.title, u.emp_no, u.manager_id = name, body.title, body.emp_no, body.manager_id
    u.wecom_userid = wx
    u.roles = ",".join(sorted(role_set))


async def _check_clearance(db: AsyncSession, u: User) -> None:
    c = await build_clearance_report(db, u.id)
    if c["text"]:
        raise BizError(f"{u.name} {c['text']}，处理完后才能停用（离职 / 调岗卡点）")


@router.post("/users")
async def create_user(body: UserIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    raw_pw = (body.password or "").strip() or default_initial_password(body.emp_no, fallback=body.username)
    u = User(username=body.username.strip(), password_hash=await hash_password_async(raw_pw))
    await _apply_user(db, u, body)
    db.add(u)
    await db.flush()
    if u.wecom_userid and u.active:
        await wecom.link_subordinates(db, u)
    await emit_assignment_changed(db)
    return await user_out(u, db)


@router.put("/users/{uid}")
async def update_user(uid: int, body: UserIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    u = await get_or_404(db, User, uid, "账号")
    if u.id == user.id:
        if not body.active:
            raise BizError("不能停用当前登录账号")
        if "ADMIN" not in body.roles:
            raise BizError("不能取消当前登录账号的系统管理员角色")
    old_manager = u.manager_id
    old_wx = u.wecom_userid
    old_roles, old_active = u.roles, u.active
    await _apply_user(db, u, body)
    if u.manager_id != old_manager:
        await db.flush()
        await emit_manager_changed(db, u)
    if body.password:
        u.password_hash = await hash_password_async(body.password)
        u.token_version = (u.token_version or 0) + 1
    if not body.active and u.active:
        await _check_clearance(db, u)
        u.token_version = (u.token_version or 0) + 1
    u.active = body.active
    if u.active and u.wecom_userid and u.wecom_userid != old_wx:
        await db.flush()
        await wecom.link_subordinates(db, u)
    if (old_manager, old_wx, old_roles, old_active) != (u.manager_id, u.wecom_userid, u.roles, u.active):
        await emit_assignment_changed(db)
    return await user_out(u, db)


@router.post("/users/{uid}/active")
async def set_user_active(uid: int, body: ActiveIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    u = await get_or_404(db, User, uid, "账号")
    if u.id == user.id and not body.active:
        raise BizError("不能停用当前登录账号")
    if not body.active and u.active:
        await _check_clearance(db, u)
        u.token_version = (u.token_version or 0) + 1
    if u.active != body.active:
        u.active = body.active
        await emit_assignment_changed(db)
    return await user_out(u, db)


async def _user_biz_refs(db: AsyncSession, uid: int) -> list[str]:
    checks = [
        ("领料申请", select(Requisition.id).where(or_(
            Requisition.user_id == uid, Requisition.created_by == uid, Requisition.approver_id == uid,
            Requisition.escalated_to_id == uid, Requisition.decided_by == uid,
            Requisition.issue_claimed_by == uid, Requisition.returned_by == uid))),
        ("领用台账", select(LedgerLine.id).where(or_(
            LedgerLine.user_id == uid, LedgerLine.holder_id == uid, LedgerLine.issued_by == uid))),
        ("流转记录", select(Event.id).where(or_(
            Event.to_user_id == uid, Event.operator_id == uid, Event.holder_id == uid, Event.reviewed_by == uid))),
        ("退库核销分摊", select(DocAlloc.id).where(DocAlloc.created_by == uid)),
        ("ERP 单据", select(ErpDoc.id).where(or_(
            ErpDoc.created_by == uid, ErpDoc.received_by == uid))),
        ("照片", select(Photo.id).where(Photo.uploader_id == uid)),
        ("单据对账", select(DocRecon.id).where(or_(
            DocRecon.owner_id == uid, DocRecon.confirmed_by == uid, DocRecon.closed_by == uid))),
        ("历史台账", select(HistoryLine.id).where(HistoryLine.imported_by == uid)),
        ("冻结记录", select(User.id).where(or_(
            and_(User.id == uid, or_(User.frozen.is_(True), User.frozen_at.is_not(None), User.unfrozen_at.is_not(None))),
            User.unfrozen_by == uid,
        ))),
    ]
    refs = [label for label, stmt in checks if await db.scalar(stmt.limit(1)) is not None]
    if any(
        isinstance(lg, dict) and lg.get("operator_id") == uid
        for logs in (await db.scalars(select(Requisition.logs).where(Requisition.logs.is_not(None)))).all()
        for lg in (logs or [])
    ):
        refs.append("申请流转记录")
    if any(uid in (c.get("requested_by"), c.get("decided_by")) for c in (await dict_changes_store(db))["items"]):
        refs.append("字典变更")
    if any(v.get("closed_by") == uid for v in (await list_period_closes(db)).values()):
        refs.append("月度关账")
    if any(
        isinstance(r, dict) and r.get("checked_by") == uid
        for rows in (await kv_list(db, "parallel:")).values()
        if isinstance(rows, list)
        for r in rows
    ):
        refs.append("双轨抽查")
    return refs


async def _delete_user_row(db: AsyncSession, u: User) -> list[User]:
    subs = list((await db.scalars(select(User).where(User.manager_id == u.id))).all())
    for sub in subs:
        sub.manager_id = None
    await db.flush()
    await delete_user_todos(db, u.id)
    await db.execute(delete(Delegate).where(or_(Delegate.principal_id == u.id, Delegate.agent_id == u.id)))
    await db.delete(u)
    await db.flush()
    return subs


@router.delete("/users/{uid}")
async def delete_user(uid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    u = await get_or_404(db, User, uid, "账号")
    if u.id == user.id:
        raise BizError("不能删除当前登录账号")
    refs = await _user_biz_refs(db, u.id)
    if refs:
        raise BizError(f"该账号已有业务记录（{'、'.join(refs)}），无法删除，请改用「停用」")
    subs = await _delete_user_row(db, u)
    for sub in subs:
        await emit_manager_changed(db, sub)
    await emit_assignment_changed(db)
    return {"ok": True}


class BatchUserRolesIn(BaseModel):
    ids: list[int]
    roles: list[str] = ["USER"]


@router.post("/users/batch-roles")
async def batch_update_user_roles(body: BatchUserRolesIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    uids = list(dict.fromkeys(body.ids))
    if not uids:
        raise BizError("请先选择要修改角色的账号")
    bad = [r for r in body.roles if r not in ROLES]
    if bad:
        raise BizError(f"角色不存在：{bad}")
    role_set = set(body.roles) | {"USER"}
    role_str = ",".join(sorted(role_set))
    updated = 0
    skipped: list[dict] = []
    for uid in uids:
        u = await db.get(User, uid)
        if not u:
            continue
        if u.id == user.id and "ADMIN" not in role_set:
            skipped.append({"id": u.id, "name": u.name, "reason": "不能取消当前登录账号的系统管理员角色"})
            continue
        u.roles = role_str
        updated += 1
    if updated:
        await emit_assignment_changed(db)
    return {"updated": updated, "skipped": skipped, "roles": sorted(role_set)}


@router.post("/users/batch-delete")
async def batch_delete_users(body: BatchIdsIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    uids = list(dict.fromkeys(body.ids))
    if not uids:
        raise BizError("请先选择要删除的账号")
    deleted_ids: set[int] = set()
    skipped: list[dict] = []
    affected_subs: dict[int, User] = {}
    for uid in uids:
        u = await db.get(User, uid)
        if not u:
            continue
        if u.id == user.id:
            skipped.append({"id": u.id, "name": u.name, "reason": "不能删除当前登录账号"})
            continue
        refs = await _user_biz_refs(db, u.id)
        if refs:
            skipped.append({"id": u.id, "name": u.name, "reason": f"已有业务记录（{'、'.join(refs)}）"})
            continue
        for sub in await _delete_user_row(db, u):
            affected_subs[sub.id] = sub
        deleted_ids.add(u.id)
    remaining_subs = [sub for sid, sub in affected_subs.items() if sid not in deleted_ids]
    for sub in remaining_subs:
        await emit_manager_changed(db, sub)
    if deleted_ids:
        await emit_assignment_changed(db)
    return {"deleted": len(deleted_ids), "skipped": skipped}


@router.get("/users/{uid}/clearance")
async def clearance(uid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    u = await get_or_404(db, User, uid, "账号")
    if not (has_role(user, "ADMIN", "APPROVER") or u.manager_id == user.id or u.id == user.id):
        raise forbid()
    c = await build_clearance_report(db, u.id)
    return {"user": u.name, "clear": not c["text"], **c}


@router.post("/users/{uid}/unfreeze")
async def unfreeze(uid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    u = await get_or_404(db, User, uid, "账号")
    can_unfreeze = (
        u.manager_id == user.id
        or (has_perm(user, "team:unfreeze") and (u.id != user.id or admin_bypasses_sod(user)))
    )
    if not can_unfreeze:
        raise forbid("冻结后由直属上级或审核人确认解冻")
    if not u.frozen:
        raise BizError("该账号未冻结")
    u.frozen = False
    u.unfrozen_at = clock.now()
    u.unfrozen_by = user.id
    await close_todos(db, "user", u.id, ("UNFREEZE",))
    await notify(db, u.id, f"{user.name} 已为您解冻新领用权限")
    return await user_out(u, db) if has_perm(user, "sys:users") else _team_member(u)


async def _attach_team_stats(db: AsyncSession, users: list[User], out: list[dict]) -> list[dict]:
    if not users:
        return out
    uids = [u.id for u in users]
    lines = list(
        (
            await db.scalars(
                select(LedgerLine).where(LedgerLine.holder_id.in_(uids), LedgerLine.voided.is_(False))
            )
        ).all()
    )
    line_ids = [ln.id for ln in lines]
    deduct: dict[int, object] = {}
    if line_ids:
        rev_ids = set(
            (await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL", Event.status == "EFFECTIVE"))).all()
        )
        evs = (
            await db.scalars(
                select(Event).where(
                    Event.line_id.in_(line_ids),
                    Event.status == "EFFECTIVE",
                    Event.etype.in_(("CONSUME", "RETURN", "SPLIT_OUT", "SCRAP")),
                )
            )
        ).all()
        for e in evs:
            if e.id in rev_ids:
                continue
            deduct[e.line_id] = D(deduct.get(e.line_id, 0)) + D(e.qty)
    today = clock.today()
    stats: dict[int, dict[str, int]] = {uid: {"active": 0, "overdue": 0, "unsigned": 0} for uid in uids}
    for ln in lines:
        st = stats[ln.holder_id]
        if not ln.signed:
            st["unsigned"] += 1
            continue
        bal = D(ln.qty) - D(deduct.get(ln.id, 0))
        if bal > 0:
            st["active"] += 1
            if ln.due_date and ln.due_date < today:
                st["overdue"] += 1
    by_uid = {u.id: u for u in users}
    names = dict((await db.execute(select(User.id, User.name).where(
        User.id.in_({u.manager_id for u in users if u.manager_id})
    ))).all())
    for item in out:
        uid = item["id"]
        item["manager_name"] = names.get(item["manager_id"])
        st = stats.get(uid, {"active": 0, "overdue": 0, "unsigned": 0})
        item["active_lines"] = st["active"]
        item["overdue_lines"] = st["overdue"]
        item["unsigned_lines"] = st["unsigned"]
        item["freeze_reason"] = by_uid[uid].freeze_reason if uid in by_uid else None
    return out


@router.get("/org/team")
async def my_team(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    chain = [{"id": a.id, "name": a.name, "title": a.title} for a in await ancestors(db, user)]
    if has_perm(user, "team:unfreeze"):
        subs = list((await db.scalars(select(User).where(
            User.active.is_(True), or_(User.id != user.id, User.frozen.is_(True))).order_by(User.id))).all())
        out = [_team_member(u) for u in subs]
        return {"subordinates": await _attach_team_stats(db, subs, out), "chain": chain}
    sub = await descendants(db, user.id)
    sub_users = [u for i in sorted(sub) if (u := await db.get(User, i)) is not None]
    out = [_team_member(u) for u in sub_users]
    return {"subordinates": await _attach_team_stats(db, sub_users, out), "chain": chain}


def _team_member(u: User) -> dict:
    return {"id": u.id, "name": u.name, "username": u.username, "title": u.title, "manager_id": u.manager_id,
            "active": u.active, "frozen": u.frozen, "emp_no": u.emp_no}


# ------------------------------------------------------------------ 代理审核
class DelegateIn(BaseModel):
    principal_id: int | None = None
    agent_id: int
    start_at: datetime
    end_at: datetime


@router.get("/delegates")
async def list_delegates(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    stmt = select(Delegate).order_by(Delegate.id.desc())
    if not is_admin(user):
        stmt = stmt.where(or_(Delegate.principal_id == user.id, Delegate.agent_id == user.id))
    rows = (await db.scalars(stmt)).all()
    if not rows:
        return []
    roster = await ApprovalRoster.load(db)
    now = clock.now()
    out = []
    for d in rows:
        p = roster.users.get(d.principal_id)
        a = roster.users.get(d.agent_id)
        out.append({
            "id": d.id,
            "principal_id": d.principal_id,
            "principal": p.name if p else None,
            "agent_id": d.agent_id,
            "agent": a.name if a else None,
            "start_at": s(d.start_at),
            "end_at": s(d.end_at),
            "active": d.id in roster.delegation_ids,
            "ended": d.end_at <= now,
            "scheduled": now < d.start_at < d.end_at,
        })
    return out


@router.post("/delegates")
async def add_delegate(body: DelegateIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if body.principal_id is not None and body.principal_id != user.id:
        if not is_admin(user):
            raise forbid("仅系统管理员可代他人设置代理审核")
        principal = await get_or_404(db, User, body.principal_id, "被代理人")
        if not principal.active:
            raise BizError("被代理人已停用")
    else:
        principal = user
    agent = await get_or_404(db, User, body.agent_id, "代理人")
    if not agent.active:
        raise BizError("代理人已停用")
    if await is_clearing(db, agent) or await is_clearing(db, principal):
        raise BizError("正在离职清零的人员不能参与代理审核")
    await validate_delegate(db, principal, agent, operator=user)
    if body.end_at <= body.start_at:
        raise BizError("结束时间须晚于开始时间")
    d = Delegate(principal_id=principal.id, agent_id=agent.id, start_at=body.start_at, end_at=body.end_at)
    db.add(d)
    await db.flush()
    if is_admin(user):
        await kv_set(db, override_key(d), True, updated_by=user.id)
    span_txt = f"{body.start_at:%m-%d %H:%M} 至 {body.end_at:%m-%d %H:%M}"
    if principal.id == user.id:
        await notify(db, agent.id, f"{principal.name} 设置您为代理审核人（{span_txt}）")
    else:
        await notify(db, agent.id, f"{user.name} 代 {principal.name} 设置您为代理审核人（{span_txt}）")
        await notify(db, principal.id, f"{user.name} 已为您设置代理审核人 {agent.name}（{span_txt}）")
    await emit_assignment_changed(db)
    return {"id": d.id}


@router.delete("/delegates/{did}")
async def end_delegate(did: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    d = await get_or_404(db, Delegate, did)
    if d.principal_id != user.id and not is_admin(user):
        raise forbid()
    d.end_at = min(d.end_at, clock.now())
    await emit_assignment_changed(db)
    return {"ok": True}


# ------------------------------------------------------------------ 企微通讯录与点选开通
class ConfirmBindingIn(BaseModel):
    user_id: int
    userid: str
    name: str
    username: str
    local_emp_no: str | None
    member_emp_no: str | None


@router.post("/admin/wecom/confirm-binding")
async def confirm_binding(body: ConfirmBindingIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """只绑定此次明确核对的两条记录，不把旧表单上的其他账号资料写回。"""
    require_perm(user, "sys:users")
    member = await db.get(WeComMember, body.userid, with_for_update=True, populate_existing=True)
    if (not member or member.userid != body.userid or not member.in_scope
            or member.status not in wecom.ACTIVE_STATUSES or await member_stale(db, member)):
        raise BizError("企微成员不在可绑定范围，请刷新通讯录后再核对", 409)
    account = await db.get(User, body.user_id, with_for_update=True, populate_existing=True)
    if (not account or not account.active or account.wecom_userid or account.username != body.username
            or account.name != body.name or member.name != body.name
            or account.emp_no != body.local_emp_no or member.emp_no != body.member_emp_no):
        raise BizError("人员资料或绑定关系已变更，请刷新后重新核对", 409)
    if account.emp_no and member.emp_no and account.emp_no.strip() != member.emp_no.strip():
        raise BizError("工号不一致，请先核实并更正资料", 409)
    if await db.scalar(select(User.id).where(User.wecom_userid == member.userid).with_for_update()):
        raise BizError("该企微成员已绑定其他账号，请刷新后重新核对", 409)
    account.wecom_userid = member.userid
    await db.flush()
    await emit_assignment_changed(db)
    return {"user_id": account.id, "userid": member.userid}


@router.get("/admin/wecom/status")
async def wecom_status(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    return await wecom.status(db)


@router.get("/admin/wecom/sync-scope")
async def wecom_get_sync_scope(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    return await wecom.sync_scope(db)


class WeComSyncScopeIn(BaseModel):
    dept_ids: list[int] = []
    include_children: bool = True


@router.put("/admin/wecom/sync-scope")
async def wecom_set_sync_scope(body: WeComSyncScopeIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    return await wecom.save_sync_scope(db, user.id, body.dept_ids, body.include_children)


@router.post("/admin/wecom/sync-depts")
async def wecom_sync_depts(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    # 结束只读鉴权事务。MySQL 的同步快照必须在取得命名锁后才建立。
    await db.rollback()
    return await wecom.sync_depts(db)


class WeComSyncIn(BaseModel):
    scope_revision: str | None = None
    dept_ids: list[int] | None = None
    include_children: bool | None = None
    only_bound_users: bool = False
    force: bool = False


@router.post("/admin/wecom/sync-contacts")
async def wecom_sync_contacts(
    body: WeComSyncIn | None = Body(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:users")
    await db.rollback()  # 同部门树入口，避免复用取锁前的鉴权快照。
    return await wecom.run_sync(
        db,
        dept_ids=body.dept_ids if body else None,
        include_children=body.include_children if body else None,
        only_bound_users=body.only_bound_users if body else False,
        force=body.force if body else False,
        scope_revision=body.scope_revision if body else None,
    )


@router.get("/admin/wecom/directory")
async def wecom_directory(
    dept_id: int | None = None,
    include_children: bool = True,
    q: str = "",
    status: str = "all",
    include_inactive: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "sys:users")
    return await wecom.directory(
        db, dept_id=dept_id, include_children=include_children, q=q,
        status_filter=status, include_inactive=include_inactive,
    )


class WeComProvisionIn(BaseModel):
    userids: list[str]
    roles: list[str] = ["USER"]
    password: str | None = None
    username: str | None = None
    emp_no: str | None = None
    title: str | None = None
    manager_id: int | None = None


@router.post("/admin/wecom/provision")
async def wecom_provision(body: WeComProvisionIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:users")
    result = await provision_members(
        db, userids=body.userids, roles=body.roles, password=body.password,
        username=body.username, emp_no=body.emp_no, title=body.title,
        manager_id=body.manager_id, format_user=user_out,
    )
    if result["created"]:
        await emit_assignment_changed(db)
    return result

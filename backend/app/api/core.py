"""登录、账号与组织、代理、主数据、字典、待办、照片、审计、定时任务手动触发。"""
from datetime import datetime

from fastapi import APIRouter, Body, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from openpyxl import load_workbook
from pydantic import BaseModel
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from .. import clock
from ..config import settings
from ..db import get_db
from ..errors import BizError, forbid, not_found
from ..models import (AuditLog, Delegate, DictItem, DocAlloc, ErpDoc, Event, HistoryLine,
                      LedgerLine, Location, Material, Photo, Project, ReconDiff,
                      Requisition, Todo, User)
from ..perms import (PERMISSIONS, ROLE_DESC, ROLES, admin_bypasses_sod, ancestors, can_view_line, descendants,
                     has_perm, has_role, is_admin, require_perm, role_perms, validate_delegate, visible_user_ids)
from ..security import current_user, default_initial_password, hash_password, make_token, verify_password
from ..services import clearance as clearancesvc
from ..services import erp as erpsvc
from ..services import jobs, ledger, master_sync, wecom
from ..services.k3cloud import K3Error
from ..services.common import close_todos, kv_get, kv_list, kv_set, notify
from ..services.hooks import emit_manager_changed
from ..services.photos import save_photo
from ..services.queries import list_period_closes
from .serial import get_or_404, s, user_out

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ 登录
class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    # 业务确认（2026-11-26）：不做输错锁定
    u = db.scalar(select(User).where(User.username == body.username.strip()))
    if not u or not u.active or not verify_password(body.password, u.password_hash):
        raise BizError("账号或密码错误", 401)
    return {"token": make_token(u, "pw"), "user": user_out(u, db)}


# ------------------------------------------------------------------ 企业微信登录（网页授权）
@router.get("/auth/config")
def auth_config():
    """登录页用：是否启用企业微信登录。"""
    return {"wecom": settings.wecom_enabled, "wms": settings.wms_enabled}


@router.get("/auth/wecom/url")
def wecom_login_url(request: Request, next: str = "/"):
    """企微内打开时，前端跳转到这个授权地址；授权后回到 /login?code=…"""
    return wecom.login_url(next, str(request.base_url))


class WecomLoginIn(BaseModel):
    code: str


@router.post("/auth/wecom")
def wecom_login(body: WecomLoginIn, db: Session = Depends(get_db)):
    u = wecom.login_by_code(db, body.code.strip())
    return {"token": make_token(u, "wx"), "user": user_out(u, db)}


@router.get("/auth/me")
def me(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = user_out(user, db)
    d["delegated_by"] = [p.name for p in db.scalars(
        select(User).join(Delegate, Delegate.principal_id == User.id).where(
            Delegate.agent_id == user.id, Delegate.start_at <= clock.now(), Delegate.end_at >= clock.now()))]
    return d


class PwIn(BaseModel):
    old: str
    new: str


@router.post("/auth/password")
def change_password(request: Request, body: PwIn, user: User = Depends(current_user)):
    if not verify_password(body.old, user.password_hash):
        raise BizError("原密码不正确")
    if len(body.new) < 8:
        raise BizError("新密码至少 8 位")
    if body.new == body.old:
        raise BizError("新密码不能与原密码相同")
    user.password_hash = hash_password(body.new)
    user.token_version = (user.token_version or 0) + 1  # 其他设备上的旧登录凭证随即失效
    # 本设备换发新凭证，免得刚改完密码就被踢出；续期响应头也换成它（之前生成的续期凭证是旧版本号，已失效）
    token = make_token(user, getattr(request.state, "login_method", None) or "pw")
    request.state.new_token = token
    return {"ok": True, "token": token}


# ------------------------------------------------------------------ 账号与组织（按岗定责，创建账号时勾选岗位）
@router.get("/roles")
def roles():
    return [
        {"code": k, "name": v, "desc": ROLE_DESC.get(k, ""), "perms": sorted(role_perms(k))}
        for k, v in ROLES.items()
    ]


@router.get("/permissions")
def permissions(user: User = Depends(current_user)):
    return [{"code": k, "name": v} for k, v in PERMISSIONS.items()]


@router.get("/users")
def list_users(q: str = "", include_inactive: bool = False, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    stmt = select(User).order_by(User.id)
    if not include_inactive:
        stmt = stmt.where(User.active.is_(True))
    if q:
        stmt = stmt.where(or_(User.name.like(f"%{q}%"), User.username.like(f"%{q}%"), User.emp_no.like(f"%{q}%")))
    return [user_out(u, db) for u in db.scalars(stmt)]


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


def _apply_user(db: Session, u: User, body: UserIn) -> None:
    username = body.username.strip()
    if not username:
        raise BizError("账号不能为空")
    if db.scalar(select(User.id).where(User.username == username, User.id != (u.id or 0))):
        raise BizError("账号已存在")
    name = body.name.strip()
    if not name:
        raise BizError("姓名不能为空")
    bad = [r for r in body.roles if r not in ROLES]
    if bad:
        raise BizError(f"角色不存在：{bad}")
    roles = set(body.roles) | {"USER"}
    if body.manager_id:
        mgr = db.get(User, body.manager_id)
        if not mgr:
            raise BizError("直属上级不存在")
        if u.id and (body.manager_id == u.id or body.manager_id in descendants(db, u.id)):
            raise BizError("直属上级不能是本人或其下属")
    wx = (body.wecom_userid or "").strip() or None
    if wx and db.scalar(select(User.id).where(User.wecom_userid == wx, User.id != (u.id or 0))):
        raise BizError(f"企业微信账号 {wx} 已绑定到其他账号")
    u.username = username
    u.name, u.title, u.emp_no, u.manager_id = name, body.title, body.emp_no, body.manager_id
    u.wecom_userid = wx
    u.roles = ",".join(sorted(roles))


@router.post("/users")
def create_user(body: UserIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:users")
    raw_pw = (body.password or "").strip() or default_initial_password(body.emp_no, fallback=body.username)
    u = User(username=body.username.strip(), password_hash=hash_password(raw_pw))
    _apply_user(db, u, body)
    db.add(u)
    db.flush()
    if u.wecom_userid and u.active:
        wecom.link_subordinates(db, u)
    return user_out(u, db)


@router.put("/users/{uid}")
def update_user(uid: int, body: UserIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:users")
    u = get_or_404(db, User, uid, "账号")
    if u.id == user.id:
        if not body.active:
            raise BizError("不能停用当前登录账号")
        if "ADMIN" not in body.roles:
            raise BizError("不能取消当前登录账号的系统管理员角色")
    old_manager = u.manager_id
    old_wx = u.wecom_userid
    _apply_user(db, u, body)
    if u.manager_id != old_manager:
        # 直属上级变了：名下行待审的续期 / 改归还日改派给新上级（业务确认 2026-11-25）
        db.flush()
        emit_manager_changed(db, u)
    if body.password:
        u.password_hash = hash_password(body.password)  # 不强制改密码，本人可随时在“修改密码”里改
        u.token_version = (u.token_version or 0) + 1  # 重置密码：此前发出的登录凭证全部失效
    if not body.active and u.active:
        _check_clearance(db, u)
    u.active = body.active
    if u.active and u.wecom_userid and u.wecom_userid != old_wx:
        db.flush()
        wecom.link_subordinates(db, u)
    return user_out(u, db)


class UserActiveIn(BaseModel):
    active: bool


@router.post("/users/{uid}/active")
def set_user_active(uid: int, body: UserActiveIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:users")
    u = get_or_404(db, User, uid, "账号")
    if u.id == user.id and not body.active:
        raise BizError("不能停用当前登录账号")
    if not body.active and u.active:
        _check_clearance(db, u)
    u.active = body.active
    return user_out(u, db)


def _user_biz_refs(db: Session, uid: int) -> list[str]:
    """检查账号是否已关联不可删除的历史业务记录。"""
    checks = [
        ("领料申请", select(Requisition.id).where(or_(
            Requisition.user_id == uid, Requisition.created_by == uid, Requisition.approver_id == uid,
            Requisition.escalated_to_id == uid, Requisition.decided_by == uid,
            Requisition.issue_claimed_by == uid, Requisition.returned_by == uid))),
        ("领用台账", select(LedgerLine.id).where(or_(
            LedgerLine.user_id == uid, LedgerLine.holder_id == uid, LedgerLine.issued_by == uid))),
        ("流转记录", select(Event.id).where(or_(
            Event.to_user_id == uid, Event.operator_id == uid, Event.holder_id == uid, Event.reviewed_by == uid))),
        ("退料/报废分摊", select(DocAlloc.id).where(DocAlloc.created_by == uid)),
        ("ERP 单据", select(ErpDoc.id).where(or_(
            ErpDoc.created_by == uid, ErpDoc.finance_by == uid, ErpDoc.received_by == uid))),
        ("照片", select(Photo.id).where(Photo.uploader_id == uid)),
        ("对账差异", select(ReconDiff.id).where(ReconDiff.owner_id == uid)),
        ("历史台账", select(HistoryLine.id).where(HistoryLine.imported_by == uid)),
        ("冻结记录", select(User.id).where(or_(
            and_(User.id == uid, or_(User.frozen.is_(True), User.frozen_at.is_not(None), User.unfrozen_at.is_not(None))),
            User.unfrozen_by == uid,
        ))),
    ]
    refs = [label for label, stmt in checks if db.scalar(stmt.limit(1)) is not None]
    if any(
        isinstance(lg, dict) and lg.get("operator_id") == uid
        for logs in db.scalars(select(Requisition.logs).where(Requisition.logs.is_not(None)))
        for lg in (logs or [])
    ):
        refs.append("申请流转记录")
    if any(uid in (c.get("requested_by"), c.get("decided_by")) for c in _dict_changes_store(db)["items"]):
        refs.append("字典变更")
    if any(v.get("closed_by") == uid for v in list_period_closes(db).values()):
        refs.append("月度关账")
    if any(
        isinstance(r, dict) and r.get("checked_by") == uid
        for rows in kv_list(db, "parallel:").values()
        if isinstance(rows, list)
        for r in rows
    ):
        refs.append("双轨抽查")
    return refs


def _delete_user_row(db: Session, u: User) -> list[User]:
    """删除尚未产生业务记录的单个账号，解除其下属的直属上级关联并返回受影响的下属列表。"""
    subs = list(db.scalars(select(User).where(User.manager_id == u.id)))
    for sub in subs:
        sub.manager_id = None
    db.flush()
    db.execute(delete(Todo).where(or_(Todo.user_id == u.id, and_(Todo.ref_type == "user", Todo.ref_id == u.id))))
    db.execute(delete(Delegate).where(or_(Delegate.principal_id == u.id, Delegate.agent_id == u.id)))
    db.delete(u)
    db.flush()
    return subs


@router.delete("/users/{uid}")
def delete_user(uid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:users")
    u = get_or_404(db, User, uid, "账号")
    if u.id == user.id:
        raise BizError("不能删除当前登录账号")
    refs = _user_biz_refs(db, u.id)
    if refs:
        raise BizError(f"该账号已有业务记录（{'、'.join(refs)}），无法删除，请改用「停用」")
    subs = _delete_user_row(db, u)
    for sub in subs:
        emit_manager_changed(db, sub)
    return {"ok": True}


class UserBatchDeleteIn(BaseModel):
    ids: list[int]


@router.post("/users/batch-delete")
def batch_delete_users(body: UserBatchDeleteIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """批量删除尚未产生业务记录的账号（便于清理历史误同步账号）；当前账号与已有业务记录的账号自动跳过。"""
    require_perm(user, "sys:users")
    uids = list(dict.fromkeys(body.ids))
    if not uids:
        raise BizError("请先选择要删除的账号")
    deleted_ids: set[int] = set()
    skipped: list[dict] = []
    affected_subs: dict[int, User] = {}
    for uid in uids:
        u = db.get(User, uid)
        if not u:
            continue
        if u.id == user.id:
            skipped.append({"id": u.id, "name": u.name, "reason": "不能删除当前登录账号"})
            continue
        refs = _user_biz_refs(db, u.id)
        if refs:
            skipped.append({"id": u.id, "name": u.name, "reason": f"已有业务记录（{'、'.join(refs)}）"})
            continue
        for sub in _delete_user_row(db, u):
            affected_subs[sub.id] = sub
        deleted_ids.add(u.id)
    remaining_subs = [sub for sid, sub in affected_subs.items() if sid not in deleted_ids]
    for sub in remaining_subs:
        emit_manager_changed(db, sub)
    return {"deleted": len(deleted_ids), "skipped": skipped}


def _clearance(db: Session, u: User) -> dict:
    b = clearancesvc.offboard_blockers(db, u.id)
    calcs = ledger.load(db, b["lines"])
    return {
        "lines": [{"id": l.id, "code": l.code, "balance": s(calcs[l.id].balance)} for l in b["lines"]],
        "transfers": [{"event_id": e.id, "code": db.get(LedgerLine, e.line_id).code,
                       "from": db.get(User, e.holder_id).name} for e in b["transfers"]],
        "reqs": [{"id": r.id, "no": r.no, "status": r.status} for r in b["reqs"]],
        "text": clearancesvc.blockers_text(b),
    }


def _check_clearance(db: Session, u: User) -> None:
    c = _clearance(db, u)
    if c["text"]:
        raise BizError(f"{u.name} {c['text']}，处理完后才能停用（离职 / 调岗卡点）")


@router.get("/users/{uid}/clearance")
def clearance(uid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """离职 / 调岗检查：名下结存必须清零。停用账号、企微通讯录同步离职人员时都会执行。"""
    u = get_or_404(db, User, uid, "账号")
    if not (has_role(user, "ADMIN", "MANAGER") or u.manager_id == user.id or u.id == user.id):
        raise forbid()
    c = _clearance(db, u)
    return {"user": u.name, "clear": not c["text"], **c}


@router.post("/users/{uid}/unfreeze")
def unfreeze(uid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = get_or_404(db, User, uid, "账号")
    can_unfreeze = (
        u.manager_id == user.id
        or (has_perm(user, "team:unfreeze") and (u.id != user.id or admin_bypasses_sod(user)))
    )
    if not can_unfreeze:
        raise forbid("冻结后由直属上级或审核员确认解冻")
    if not u.frozen:
        raise BizError("该账号未冻结")
    u.frozen = False
    u.unfrozen_at = clock.now()
    u.unfrozen_by = user.id
    close_todos(db, "user", u.id, ("UNFREEZE",))
    notify(db, u.id, f"{user.name} 已为您解冻新领用权限")
    return user_out(u, db)


@router.post("/users/import")
def import_users(file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """批量建号（可选）。列：序号 | 岗位 | 姓名 | 直属上级 | 账号 | 角色(逗号分隔代码) | 企微UserID。
    角色列为空时只开申请人；企微 UserID 可空，之后由通讯录同步按姓名自动绑定。"""
    require_perm(user, "sys:users")
    ws = load_workbook(file.file, read_only=True, data_only=True).active
    rows = [r for r in ws.iter_rows(min_row=2, values_only=True) if r and r[2]]
    created = 0
    by_name = {u.name: u for u in db.scalars(select(User))}
    for r in rows:
        name = str(r[2]).strip()
        if name in by_name:
            continue
        username = str(r[4]).strip() if len(r) > 4 and r[4] else name
        roles = {x.strip() for x in str(r[5]).split(",")} if len(r) > 5 and r[5] else set()
        wx = str(r[6]).strip() if len(r) > 6 and r[6] else None
        if wx and db.scalar(select(User.id).where(User.wecom_userid == wx)):
            wx = None
        u = User(username=username, name=name, title=str(r[1] or ""),
                 password_hash=hash_password(default_initial_password(None, fallback=username)),
                 roles=",".join(sorted((roles & set(ROLES)) | {"USER"})), wecom_userid=wx)
        db.add(u)
        by_name[name] = u
        created += 1
    db.flush()
    for r in rows:
        mgr = str(r[3] or "").strip()
        if mgr and mgr != "/" and mgr in by_name:
            u = by_name[str(r[2]).strip()]
            m = by_name[mgr]
            if m.id != u.id and m.id not in descendants(db, u.id):
                u.manager_id = m.id
    return {"created": created, "initial_password": "adt#+工号/账号"}


@router.get("/org/team")
def my_team(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if has_perm(user, "team:unfreeze"):
        subs = list(db.scalars(select(User).where(
            User.active.is_(True), or_(User.id != user.id, User.frozen.is_(True))).order_by(User.id)))
        return {"subordinates": [user_out(u, db) for u in subs],
                "chain": [user_out(a) for a in ancestors(db, user)]}
    sub = descendants(db, user.id)
    return {"subordinates": [user_out(db.get(User, i), db) for i in sorted(sub)],
            "chain": [user_out(a) for a in ancestors(db, user)]}


# ------------------------------------------------------------------ 代理审核
class DelegateIn(BaseModel):
    agent_id: int
    start_at: datetime
    end_at: datetime


@router.get("/delegates")
def list_delegates(user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Delegate).order_by(Delegate.id.desc())
    if not is_admin(user):
        stmt = stmt.where(or_(Delegate.principal_id == user.id, Delegate.agent_id == user.id))
    rows = db.scalars(stmt)
    return [{"id": d.id, "principal": db.get(User, d.principal_id).name, "agent": db.get(User, d.agent_id).name,
             "start_at": s(d.start_at), "end_at": s(d.end_at),
             "active": d.start_at <= clock.now() <= d.end_at} for d in rows]


@router.post("/delegates")
def add_delegate(body: DelegateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    agent = get_or_404(db, User, body.agent_id, "代理人")
    validate_delegate(db, user, agent)
    if body.end_at <= body.start_at:
        raise BizError("结束时间须晚于开始时间")
    d = Delegate(principal_id=user.id, agent_id=agent.id, start_at=body.start_at, end_at=body.end_at)
    db.add(d)
    db.flush()
    notify(db, agent.id, f"{user.name} 设置您为代理审核人（{body.start_at:%m-%d %H:%M} 至 {body.end_at:%m-%d %H:%M}）")
    return {"id": d.id}


@router.delete("/delegates/{did}")
def end_delegate(did: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_or_404(db, Delegate, did)
    if d.principal_id != user.id and not is_admin(user):
        raise forbid()
    d.end_at = min(d.end_at, clock.now())
    return {"ok": True}


# ------------------------------------------------------------------ 主数据
@router.get("/projects")
def projects(q: str = "", include_closed: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Project).order_by(Project.code)
    if q:
        stmt = stmt.where(or_(Project.code.like(f"%{q}%"), Project.name.like(f"%{q}%")))
    if not include_closed:
        stmt = stmt.where(Project.closed.is_(False))
    return [{"id": p.id, "code": p.code, "name": p.name, "customer_code": p.customer_code, "closed": p.closed,
             "source": p.source} for p in db.scalars(stmt.limit(200))]


class ProjectIn(BaseModel):
    code: str
    name: str
    customer_code: str | None = None
    closed: bool = False


@router.post("/projects")
def save_project(body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """ERP 项目档案镜像（只读同步 / 导入 / 手工维护）。"""
    require_perm(user, "master:edit")
    p = db.scalar(select(Project).where(Project.code == body.code.strip())) or Project(code=body.code.strip())
    p.name, p.customer_code, p.closed = body.name, body.customer_code, body.closed
    db.add(p)
    db.flush()
    return {"id": p.id}


@router.get("/materials")
def materials(q: str = "", include_inactive: bool = False, user: User = Depends(current_user),
              db: Session = Depends(get_db)):
    stmt = select(Material).order_by(Material.code)
    if q:
        stmt = stmt.where(or_(Material.code.like(f"%{q}%"), Material.name.like(f"%{q}%"), Material.spec.like(f"%{q}%")))
    if not include_inactive:
        stmt = stmt.where(Material.active.is_(True))
    return [{"id": m.id, "code": m.code, "name": m.name, "spec": m.spec, "unit": m.unit,
             "unit_price": s(m.unit_price), "category": m.category, "active": m.active,
             "erp_id": m.erp_id, "synced_at": s(m.synced_at)} for m in db.scalars(stmt.limit(200))]


class MaterialIn(BaseModel):
    code: str
    name: str
    spec: str | None = None
    unit: str
    unit_price: float | None = None
    category: str | None = None


@router.post("/materials")
def save_material(body: MaterialIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "master:edit")
    m = db.scalar(select(Material).where(Material.code == body.code.strip())) or Material(code=body.code.strip())
    m.name, m.spec, m.unit, m.unit_price, m.category = body.name, body.spec, body.unit, body.unit_price, body.category
    db.add(m)
    db.flush()
    return {"id": m.id}


@router.post("/master/import/{kind}")
def import_master(kind: str, file: UploadFile = File(...), user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    if kind not in ("project", "material"):
        raise not_found()
    return {"count": erpsvc.import_master_xlsx(db, user, kind, file.file)}


@router.get("/master/sync/status")
def master_sync_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """金蝶物料同步状态：是否已配置接口、最近同步时间与结果。"""
    return master_sync.status(db)


@router.post("/master/sync/material")
def master_sync_material(full: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """立即从金蝶同步物料。默认增量（按修改日期），full=true 全量。"""
    require_perm(user, "master:edit")
    try:
        return master_sync.sync_materials(db, full=full)
    except K3Error as e:
        raise BizError(str(e), 502)


@router.get("/locations")
def locations(kind: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Location).where(Location.active.is_(True)).order_by(Location.kind, Location.code)
    if kind:
        stmt = stmt.where(Location.kind == kind)
    return [{"id": l.id, "code": l.code, "name": l.name, "kind": l.kind} for l in db.scalars(stmt)]


class LocationIn(BaseModel):
    code: str
    name: str
    kind: str = "STOCK"
    active: bool = True


@router.post("/locations")
def save_location(body: LocationIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "wh:location")
    if body.kind not in ("STOCK", "STATION", "SCRAP_BOX"):
        raise BizError("位置类型只能是库位 / 工位 / 报废箱")
    loc = db.scalar(select(Location).where(Location.code == body.code.strip())) or Location(code=body.code.strip())
    loc.name, loc.kind, loc.active = body.name, body.kind, body.active
    db.add(loc)
    db.flush()
    return {"id": loc.id}


# ------------------------------------------------------------------ 字典（变更需管理员批准）
@router.get("/dicts")
def dicts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    out: dict[str, list] = {}
    for d in db.scalars(select(DictItem).order_by(DictItem.dict_type, DictItem.sort, DictItem.code)):
        out.setdefault(d.dict_type, []).append({"code": d.code, "name": d.name, "meaning": d.meaning,
                                                "active": d.active, "version": d.version})
    return out


DICT_CHANGES_KEY = "dict_changes"


def _dict_changes_store(db: Session) -> dict:
    raw = kv_get(db, DICT_CHANGES_KEY)
    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        return {"seq": int(raw.get("seq") or 0), "items": list(raw["items"])}
    return {"seq": 0, "items": []}


def _find_dict_change(db: Session, cid: int) -> dict | None:
    return next((c for c in _dict_changes_store(db)["items"] if c.get("id") == cid), None)


class DictChangeIn(BaseModel):
    dict_type: str
    action: str
    code: str
    name: str | None = None
    meaning: str | None = None
    reason: str


@router.get("/dict-changes")
def dict_changes(user: User = Depends(current_user), db: Session = Depends(get_db)):
    items = sorted(_dict_changes_store(db)["items"], key=lambda x: x["id"], reverse=True)
    users = {u.id: u.name for u in db.scalars(select(User))}
    return [{"id": c["id"], "dict_type": c["dict_type"], "action": c["action"], "code": c["code"], "name": c.get("name"),
             "reason": c["reason"], "status": c["status"], "requested_by": users.get(c["requested_by"]),
             "created_at": c.get("created_at")} for c in items]


@router.post("/dict-changes")
def request_dict_change(body: DictChangeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "dict:propose")
    if body.action not in ("ADD", "DISABLE", "RENAME"):
        raise BizError("只能新增、停用或改名，不允许删除")
    if not body.reason.strip():
        raise BizError("请填写变更原因")
    exists = db.scalar(select(DictItem).where(DictItem.dict_type == body.dict_type, DictItem.code == body.code))
    if body.action == "ADD" and exists:
        raise BizError("编码已存在")
    if body.action != "ADD" and not exists:
        raise BizError("编码不存在")
    store = _dict_changes_store(db)
    cid = store["seq"] + 1
    store["seq"] = cid
    store["items"].append({
        "id": cid,
        **body.model_dump(),
        "status": "PENDING",
        "requested_by": user.id,
        "decided_by": None,
        "created_at": clock.now().isoformat(sep=" "),
        "decided_at": None,
    })
    kv_set(db, DICT_CHANGES_KEY, store, updated_by=user.id)
    from ..services.common import add_todo, users_with_role

    for mgr in users_with_role(db, "MANAGER"):
        add_todo(db, mgr.id, "DICT_APPROVE", f"字典变更待批准：{body.dict_type} {body.action} {body.code}", "dictchange", cid)
    return {"id": cid}


@router.post("/dict-changes/{cid}/decide")
def decide_dict_change(cid: int, approve: bool, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "dict:approve")
    store = _dict_changes_store(db)
    c = next((x for x in store["items"] if x.get("id") == cid), None)
    if c is None:
        raise not_found("记录")
    if c["status"] != "PENDING":
        raise BizError("已处理")
    c["status"] = "APPROVED" if approve else "REJECTED"
    c["decided_by"] = user.id
    c["decided_at"] = clock.now().isoformat(sep=" ")
    kv_set(db, DICT_CHANGES_KEY, store, updated_by=user.id)
    close_todos(db, "dictchange", cid)
    if approve:
        item = db.scalar(select(DictItem).where(DictItem.dict_type == c["dict_type"], DictItem.code == c["code"]))
        if c["action"] == "ADD":
            db.add(DictItem(dict_type=c["dict_type"], code=c["code"], name=c.get("name") or c["code"],
                            meaning=c.get("meaning"), sort=99))
        elif c["action"] == "DISABLE":
            item.active, item.version = False, item.version + 1
        else:
            item.name, item.version = c.get("name") or item.name, item.version + 1
    return {"ok": True}


# ------------------------------------------------------------------ 待办
@router.get("/todos")
def todos(state: str = "OPEN", user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Todo).where(Todo.user_id == user.id).order_by(Todo.id.desc()).limit(300)
    if state != "ALL":
        stmt = stmt.where(Todo.state == state)
    return [{"id": t.id, "kind": t.kind, "title": t.title, "ref_type": t.ref_type, "ref_id": t.ref_id, "level": t.level,
             "is_notice": t.is_notice, "due_at": s(t.due_at), "state": t.state, "created_at": s(t.created_at),
             "overdue": bool(t.due_at and t.due_at < clock.now()),
             "wecom_todo_id": t.wecom_todo_id, "wecom_todo_state": t.wecom_todo_state} for t in db.scalars(stmt)]


@router.get("/todos/count")
def todo_count(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """未完成待办数；by_kind 为各类待办（不含通知）的数量，电脑版侧栏、工作台按此在对应功能上标数字。"""
    rows = db.execute(select(Todo.kind, Todo.is_notice, func.count()).where(Todo.user_id == user.id, Todo.state == "OPEN")
                      .group_by(Todo.kind, Todo.is_notice)).all()
    by_kind: dict[str, int] = {}
    for kind, is_notice, n in rows:
        if not is_notice:
            by_kind[kind] = by_kind.get(kind, 0) + n
    return {"tasks": sum(by_kind.values()), "notices": sum(n for _, is_notice, n in rows if is_notice), "by_kind": by_kind}


@router.post("/todos/{tid}/read")
def read_notice(tid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = get_or_404(db, Todo, tid)
    if t.user_id != user.id:
        raise forbid()
    if not t.is_notice:
        raise BizError("待办事项需完成对应操作后自动关闭")
    t.state, t.done_at = "DONE", clock.now()
    return {"ok": True}


# ------------------------------------------------------------------ 企业微信 JS-SDK 与原生待办
def _can_sync_wecom_todo(db: Session, user: User, t: Todo) -> bool:
    """允许将某条站内待办同步到企微原生待办的人员：待办本人、管理员，或该业务单据的发起/经手/可见人。"""
    if t.user_id == user.id or is_admin(user):
        return True
    if t.ref_type == "req" and t.ref_id:
        r = db.get(Requisition, t.ref_id)
        return bool(
            r and (user.id in (r.user_id, r.created_by, r.approver_id, r.decided_by, r.escalated_to_id)
                   or has_perm(user, "issue:view", "req:approve"))
        )
    if t.ref_type == "line" and t.ref_id:
        ln = db.get(LedgerLine, t.ref_id)
        return bool(ln and can_view_line(db, user, ln))
    if t.ref_type == "event" and t.ref_id:
        ev = db.get(Event, t.ref_id)
        if not ev:
            return False
        if user.id in (ev.operator_id, ev.holder_id, ev.to_user_id):
            return True
        ln = db.get(LedgerLine, ev.line_id)
        return bool(ln and can_view_line(db, user, ln))
    if t.ref_type == "diff":
        return has_perm(user, "recon:view")
    if t.ref_type in ("erpline", "erpdoc"):
        return has_perm(user, "erp:view")
    if t.ref_type == "dictchange" and t.ref_id:
        dc = _find_dict_change(db, t.ref_id)
        return bool(dc and (dc.get("requested_by") == user.id or has_perm(user, "dict:approve")))
    if t.ref_type == "user" and t.ref_id:
        vis = visible_user_ids(db, user)
        return vis is None or t.ref_id in vis
    return False


@router.get("/wecom/jssdk/signature")
def wecom_jssdk_signature(url: str, type: str = "both", user: User = Depends(current_user)):
    """生成企业微信前端 JS-SDK（ww.register）所需的企业与应用签名。"""
    try:
        return wecom.jssdk_signature(url, kind=type)
    except wecom.WeComError as e:
        raise BizError(str(e), 502)


@router.get("/wecom/todos/drafts")
def wecom_todo_drafts(
    ids: str = "",
    ref_type: str = "",
    ref_id: int | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """返回可调用企微 JS-SDK ww.createTodo 唤起创建的预填待办草稿（按事项聚合参与人）。"""
    if not settings.wecom_enabled:
        return {"enabled": False, "drafts": []}
    if ids.strip():
        parsed: list[int] = []
        for part in ids.split(","):
            p = part.strip()
            if p.isdigit():
                parsed.append(int(p))
        parsed = list(dict.fromkeys(parsed))[:100]
        if not parsed:
            return {"enabled": True, "drafts": []}
        rows = list(db.scalars(select(Todo).where(Todo.id.in_(parsed)).order_by(Todo.id)))
    elif ref_type.strip() and ref_id is not None:
        rows = list(
            db.scalars(
                select(Todo).where(
                    Todo.ref_type == ref_type.strip(),
                    Todo.ref_id == ref_id,
                    Todo.state == "OPEN",
                    Todo.is_notice.is_(False),
                    Todo.wecom_todo_id.is_(None),
                ).order_by(Todo.id)
            )
        )
    else:
        rows = list(
            db.scalars(
                select(Todo).where(
                    Todo.user_id == user.id,
                    Todo.state == "OPEN",
                    Todo.is_notice.is_(False),
                    Todo.wecom_todo_id.is_(None),
                ).order_by(Todo.id.desc()).limit(50)
            )
        )
    allowed = [t for t in rows if _can_sync_wecom_todo(db, user, t)]
    return {"enabled": True, "drafts": wecom.build_todo_drafts(db, allowed)}


class WeComTodoBindIn(BaseModel):
    todo_ids: list[int]
    wecom_todo_id: str


@router.post("/wecom/todos/bind")
def wecom_todo_bind(body: WeComTodoBindIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """前端 ww.createTodo 创建成功后回传 todoId，与站内待办绑定以便办结时自动销项。"""
    tids = list(dict.fromkeys(int(i) for i in (body.todo_ids or [])))[:100]
    if not tids:
        raise BizError("请指定要绑定的站内待办")
    rows = list(db.scalars(select(Todo).where(Todo.id.in_(tids)).order_by(Todo.id)))
    if not rows:
        raise not_found("待办")
    if any(not _can_sync_wecom_todo(db, user, t) for t in rows):
        raise forbid()
    return wecom.bind_wecom_todo(db, rows, body.wecom_todo_id)


class WeComTodoFallbackIn(BaseModel):
    todo_ids: list[int]


@router.post("/wecom/todos/fallback")
def wecom_todo_fallback(body: WeComTodoFallbackIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """企微内唤起原生待办取消或失败时，兜底改发企微自建应用提醒卡片，避免处理人漏单。"""
    tids = list(dict.fromkeys(int(i) for i in (body.todo_ids or [])))[:100]
    if not tids:
        return {"ok": True, "queued": 0}
    rows = list(db.scalars(select(Todo).where(Todo.id.in_(tids)).order_by(Todo.id)))
    if not rows:
        return {"ok": True, "queued": 0}
    if any(not _can_sync_wecom_todo(db, user, t) for t in rows):
        raise forbid()
    return wecom.fallback_push_todos(db, rows)


# ------------------------------------------------------------------ 照片
@router.post("/photos")
async def upload_photo(file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = save_photo(db, user, await file.read())
    return {"id": p.id, "size": p.size}


@router.get("/photos/{pid}")
def get_photo(pid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = get_or_404(db, Photo, pid, "照片")
    if not _can_view_photo(db, user, p):
        raise forbid("无权查看该照片")
    return FileResponse(settings.photo_dir / p.path, media_type="image/jpeg")


def _can_view_photo(db: Session, user: User, p: Photo) -> bool:
    """上传人本人、全局可见角色，或能看到引用这张照片的领用行的人。"""
    if p.uploader_id == user.id or visible_user_ids(db, user) is None:
        return True
    from ..models import Event

    # JSON_CONTAINS(照片列表, '5')：MySQL 8 与 MariaDB 都支持，候选值以 JSON 文本传入
    line_ids = set(db.scalars(select(Event.line_id).where(func.json_contains(Event.photos, str(p.id)) == 1)))
    return any(can_view_line(db, user, l) for l in db.scalars(select(LedgerLine).where(LedgerLine.id.in_(line_ids or {0}))))


# ------------------------------------------------------------------ 审计与任务
@router.get("/audit")
def audit(limit: int = 200, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:audit")
    names = {u.id: u.name for u in db.scalars(select(User))}
    return [{"id": a.id, "user": names.get(a.user_id), "method": a.method, "path": a.path, "status": a.status,
             "body": a.body, "ip": a.ip, "at": s(a.at)}
            for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))]


@router.get("/admin/wecom/status")
def wecom_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:users")
    return wecom.status(db)


@router.get("/admin/wecom/sync-scope")
def wecom_get_sync_scope(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """获取当前企微通讯录同步范围（网页已选部门节点 / .env 配置 / 应用可见范围）。"""
    require_perm(user, "sys:users")
    return wecom.sync_scope(db)


class WeComSyncScopeIn(BaseModel):
    dept_ids: list[int] = []
    include_children: bool = True


@router.put("/admin/wecom/sync-scope")
def wecom_set_sync_scope(body: WeComSyncScopeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """保存网页选择的企微同步部门节点（存 sys_setting，空列表表示清除网页覆盖）。"""
    require_perm(user, "sys:users")
    return wecom.save_sync_scope(db, user.id, body.dept_ids, body.include_children)


@router.post("/admin/wecom/sync-depts")
def wecom_sync_depts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """仅同步企业微信部门架构树（不拉取成员，秒级完成），供管理员挑选同步节点。"""
    require_perm(user, "sys:users")
    try:
        return wecom.sync_depts(db)
    except wecom.WeComError as e:
        raise BizError(str(e), 502)


class WeComSyncIn(BaseModel):
    dept_ids: list[int] | None = None
    include_children: bool | None = None
    only_bound_users: bool = False
    force: bool = False


@router.post("/admin/wecom/sync-contacts")
def wecom_sync_contacts(body: WeComSyncIn | None = Body(default=None),
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    """从企业微信同步通讯录目录缓存（支持指定部门节点或仅核对已开通账号），绝不自动新建账号。"""
    require_perm(user, "sys:users")
    try:
        return wecom.run_sync(
            db,
            dept_ids=body.dept_ids if body else None,
            include_children=body.include_children if body else None,
            only_bound_users=body.only_bound_users if body else False,
            force=body.force if body else False,
        )
    except wecom.WeComError as e:
        raise BizError(str(e), 502)


@router.get("/admin/wecom/directory")
def wecom_directory(dept_id: int | None = None, include_children: bool = True, q: str = "",
                    status: str = "all", include_inactive: bool = False,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    """查看已同步的企微部门架构与成员目录（含开通状态、工号、直属上级匹配结果）。"""
    require_perm(user, "sys:users")
    return wecom.directory(db, dept_id=dept_id, include_children=include_children, q=q,
                           status_filter=status, include_inactive=include_inactive)


class WeComProvisionIn(BaseModel):
    userids: list[str]
    roles: list[str] = ["USER"]
    password: str | None = None
    username: str | None = None
    emp_no: str | None = None
    title: str | None = None
    manager_id: int | None = None


@router.post("/admin/wecom/provision")
def wecom_provision(body: WeComProvisionIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """从企微通讯录缓存中单人或批量开通系统账号，自动带入工号、岗位、UserID 并关联直属上级。"""
    require_perm(user, "sys:users")
    return wecom.provision_members(db, userids=body.userids, roles=body.roles, password=body.password,
                                   username=body.username, emp_no=body.emp_no, title=body.title,
                                   manager_id=body.manager_id, format_user=user_out)


@router.post("/admin/jobs/{name}")
def run_job(name: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:audit")
    fn = {"tick": jobs.tick, "quarter_hour": jobs.quarter_hour, "daily": jobs.daily, "weekly": jobs.weekly,
          "quarterly": jobs.quarterly, "monthly": jobs.monthly}.get(name)
    if not fn:
        raise not_found("任务")
    return fn(db)

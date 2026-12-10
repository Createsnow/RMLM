"""运维与通用协同模块路由：站内待办、企微 JS-SDK 与原生待办、现场照片、审计日志、定时任务触发。"""
from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...core.config import settings
from ...core.errors import BizError, forbid, not_found
from ...db.models import AuditLog, Event, LedgerLine, Photo, Requisition, Todo, User
from ...platform import wecom
from ...platform.common import close_todo
from ...platform.photos import save_photo
from ...platform.policies import can_view_line, has_perm, is_admin, require_perm, visible_user_ids
from ...platform.queries import dict_changes_store
from .services import jobs

router = APIRouter(prefix="/api")


def _find_dict_change(db: Session, cid: int) -> dict | None:
    return next((c for c in dict_changes_store(db)["items"] if c.get("id") == cid), None)


@router.get("/todos")
def todos(
    state: str = "OPEN",
    scope: str = "mine",
    user_id: int | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if scope not in ("mine", "all"):
        raise BizError("scope 参数不正确")
    view_others = scope == "all" or (user_id is not None and user_id != user.id)
    if view_others and not is_admin(user):
        raise forbid("仅系统管理员可查看他人或全员待办")
    stmt = select(Todo).order_by(Todo.id.desc()).limit(300)
    if view_others:
        if user_id is not None:
            stmt = stmt.where(Todo.user_id == user_id)
    else:
        stmt = stmt.where(Todo.user_id == user.id)
    if state != "ALL":
        stmt = stmt.where(Todo.state == state)
    rows = list(db.scalars(stmt))
    uids = {t.user_id for t in rows}
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(uids)))} if uids else {}
    return [
        {
            "id": t.id, "user_id": t.user_id, "user_name": names.get(t.user_id),
            "kind": t.kind, "title": t.title, "ref_type": t.ref_type, "ref_id": t.ref_id,
            "level": t.level, "is_notice": t.is_notice, "due_at": s(t.due_at), "state": t.state,
            "created_at": s(t.created_at), "overdue": bool(t.due_at and t.due_at < clock.now()),
            "wecom_todo_id": t.wecom_todo_id, "wecom_todo_state": t.wecom_todo_state,
        }
        for t in rows
    ]


@router.get("/todos/count")
def todo_count(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Todo.kind, Todo.is_notice, func.count())
        .where(Todo.user_id == user.id, Todo.state == "OPEN")
        .group_by(Todo.kind, Todo.is_notice)
    ).all()
    by_kind: dict[str, int] = {}
    for kind, is_notice, n in rows:
        if not is_notice:
            by_kind[kind] = by_kind.get(kind, 0) + n
    return {"tasks": sum(by_kind.values()), "notices": sum(n for _, is_notice, n in rows if is_notice), "by_kind": by_kind}


@router.post("/todos/{tid}/read")
def read_notice(tid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = get_or_404(db, Todo, tid)
    if t.user_id != user.id and not is_admin(user):
        raise forbid()
    if not t.is_notice:
        raise BizError("待办事项需完成对应操作后自动关闭")
    close_todo(db, t)
    return {"ok": True}


@router.post("/todos/{tid}/close")
def close_any_todo(tid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not is_admin(user):
        raise forbid("仅系统管理员可强制关闭待办事项")
    t = get_or_404(db, Todo, tid, "待办")
    close_todo(db, t)
    return {"ok": True}


def _can_sync_wecom_todo(db: Session, user: User, t: Todo) -> bool:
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
    if not settings.wecom_enabled:
        return {"enabled": False, "drafts": [], "fallback_todo_ids": []}
    if ids.strip():
        parsed: list[int] = []
        for part in ids.split(","):
            p = part.strip()
            if p.isdigit():
                parsed.append(int(p))
        parsed = list(dict.fromkeys(parsed))[:500]
        if not parsed:
            return {"enabled": True, "drafts": [], "fallback_todo_ids": []}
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
    drafts, overflow_ids = wecom.partition_todo_drafts(db, allowed)
    return {"enabled": True, "drafts": drafts, "fallback_todo_ids": overflow_ids}


class WeComTodoBindIn(BaseModel):
    todo_ids: list[int]
    wecom_todo_id: str


@router.post("/wecom/todos/bind")
def wecom_todo_bind(body: WeComTodoBindIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    tids = list(dict.fromkeys(int(i) for i in (body.todo_ids or [])))[:500]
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
    tids = list(dict.fromkeys(int(i) for i in (body.todo_ids or [])))[:500]
    if not tids:
        return {"ok": True, "queued": 0}
    rows = list(db.scalars(select(Todo).where(Todo.id.in_(tids)).order_by(Todo.id)))
    if not rows:
        return {"ok": True, "queued": 0}
    if any(not _can_sync_wecom_todo(db, user, t) for t in rows):
        raise forbid()
    return wecom.fallback_push_todos(db, rows)


def _can_view_photo(db: Session, user: User, p: Photo) -> bool:
    if p.uploader_id == user.id or visible_user_ids(db, user) is None:
        return True
    line_ids = set(db.scalars(select(Event.line_id).where(func.json_contains(Event.photos, str(p.id)) == 1)))
    return any(can_view_line(db, user, l) for l in db.scalars(select(LedgerLine).where(LedgerLine.id.in_(line_ids or {0}))))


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


@router.get("/audit")
def audit(limit: int = 200, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:audit")
    names = {u.id: u.name for u in db.scalars(select(User))}
    return [
        {
            "id": a.id, "user": names.get(a.user_id), "method": a.method, "path": a.path,
            "status": a.status, "body": a.body, "ip": a.ip, "at": s(a.at),
        }
        for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))
    ]


@router.post("/admin/jobs/{name}")
def run_job(name: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:audit")
    fn = {
        "tick": jobs.tick, "quarter_hour": jobs.quarter_hour, "daily": jobs.daily,
        "weekly": jobs.weekly, "quarterly": jobs.quarterly, "monthly": jobs.monthly,
    }.get(name)
    if not fn:
        raise not_found("任务")
    return fn(db)

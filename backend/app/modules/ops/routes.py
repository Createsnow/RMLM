"""运维与通用协同模块路由：站内待办、企微 JS-SDK 与原生待办、现场照片、审计日志、定时任务触发。"""
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...core.config import settings
from ...core.errors import BizError, forbid, not_found
from ...db.models import AuditLog, Event, LedgerLine, Photo, Requisition, Todo, User
from ...platform import wecom
from ...platform.common import close_todo, delete_todo, delete_todos
from ...platform.photos import save_photo
from ...platform.policies import can_view_line, has_perm, is_admin, require_perm, visible_user_ids
from ...platform.policies.approval import ApprovalPlan, ApprovalRoster
from ...platform.policies.ops_alerts import alert_summary_sql, restricted_alert
from ...platform.queries import dict_changes_store
from ...schemas import BatchIdsIn
from ..ledger import api as ledger
from ..requisition import api as requisition
from .services import jobs

router = APIRouter(prefix="/api")


async def _find_dict_change(db: AsyncSession, cid: int) -> dict | None:
    return next((c for c in (await dict_changes_store(db))["items"] if c.get("id") == cid), None)


@router.get("/todos")
async def todos(
    state: str = "OPEN",
    scope: str = "mine",
    user_id: int | None = None,
    q: Annotated[str, Query(max_length=255)] = "",
    kind: str = "",
    category: Literal["", "task", "notice"] = "",
    due: Literal["", "late", "today", "future", "none"] = "",
    created_from: date | None = None,
    created_to: date | None = None,
    page: Annotated[int | None, Query(ge=1)] = None,
    page_size: Annotated[int, Query(ge=1, le=300)] = 20,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if scope not in ("mine", "all"):
        raise BizError("scope 参数不正确")
    view_others = scope == "all" or (user_id is not None and user_id != user.id)
    if view_others and not is_admin(user):
        raise forbid("仅系统管理员可查看他人或全员待办")
    if created_from and created_to and created_from > created_to:
        raise BizError("产生日期的起始日期不能晚于结束日期")
    if due and state != "OPEN":
        raise BizError("仅未完成事项可按截止期限筛选")

    now = clock.now()
    summary = alert_summary_sql(user)
    stmt = select(Todo, summary)
    owner = user_id if view_others else user.id
    if owner is not None:
        stmt = stmt.where(Todo.user_id == owner)
    if state != "ALL":
        stmt = stmt.where(Todo.state == state)
    keyword = q.strip()
    if keyword:
        stmt = stmt.where(func.coalesce(summary, Todo.title).icontains(keyword, autoescape=True))
    if category:
        stmt = stmt.where(Todo.is_notice.is_(category == "notice"))
    if created_from:
        stmt = stmt.where(Todo.created_at >= datetime.combine(created_from, time.min))
    if created_to and created_to < date.max:
        stmt = stmt.where(Todo.created_at < datetime.combine(created_to + timedelta(days=1), time.min))
    if due:
        tomorrow = datetime.combine(now.date() + timedelta(days=1), time.min)
        if due == "late":
            stmt = stmt.where(Todo.due_at < now)
        elif due == "today":
            stmt = stmt.where(Todo.due_at >= now, Todo.due_at < tomorrow)
        elif due == "future":
            stmt = stmt.where(Todo.due_at >= tomorrow)
        else:
            stmt = stmt.where(Todo.due_at.is_(None))

    if page is not None:
        # 类型标签显示其余条件下的完整分布，不受已选类型和当前页影响。
        counts = await db.execute(
            stmt.with_only_columns(Todo.kind, func.count())
            .group_by(Todo.kind)
            .order_by(func.max(Todo.id).desc())
        )
        by_kind = {k: n for k, n in counts}
        total = by_kind.get(kind, 0) if kind else sum(by_kind.values())
        offset = (page - 1) * page_size
        if offset >= total:
            return {"items": [], "total": total, "by_kind": by_kind}
        stmt = stmt.offset(offset).limit(page_size)
    else:
        # 电脑和手机首页仍使用原有数组响应。
        stmt = stmt.limit(300)
    if kind:
        stmt = stmt.where(Todo.kind == kind)
    rows = (await db.execute(stmt.order_by(Todo.id.desc()))).all()
    uids = {t.user_id for t, _ in rows}
    names = {u.id: u.name for u in (await db.scalars(select(User).where(User.id.in_(uids)))).all()} if uids else {}
    items = [
        {
            "id": t.id, "user_id": t.user_id, "user_name": names.get(t.user_id),
            "kind": t.kind, "title": masked or t.title, "ref_type": t.ref_type,
            "ref_id": None if masked else t.ref_id,
            "level": t.level, "is_notice": t.is_notice, "due_at": s(t.due_at), "state": t.state,
            "created_at": s(t.created_at), "overdue": bool(t.due_at and t.due_at < now),
            "wecom_todo_id": None if masked else t.wecom_todo_id,
            "wecom_todo_state": None if masked else t.wecom_todo_state,
        }
        for t, masked in rows
    ]
    if page is None:
        return items
    return {"items": items, "total": total, "by_kind": by_kind}


@router.get("/todos/count")
async def todo_count(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(
            select(Todo.kind, Todo.is_notice, func.count())
            .where(Todo.user_id == user.id, Todo.state == "OPEN")
            .group_by(Todo.kind, Todo.is_notice)
        )
    ).all()
    by_kind: dict[str, int] = {}
    for kind, is_notice, n in rows:
        if not is_notice:
            by_kind[kind] = by_kind.get(kind, 0) + n
    return {"tasks": sum(by_kind.values()), "notices": sum(n for _, is_notice, n in rows if is_notice), "by_kind": by_kind}


@router.post("/todos/{tid}/read")
async def read_notice(tid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    t = await get_or_404(db, Todo, tid)
    if t.user_id != user.id and not is_admin(user):
        raise forbid()
    if not t.is_notice:
        raise BizError("待办事项需完成对应操作后自动关闭")
    await close_todo(db, t)
    return {"ok": True}


@router.post("/todos/{tid}/close")
async def close_any_todo(tid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not is_admin(user):
        raise forbid("仅系统管理员可强制关闭待办事项")
    t = await get_or_404(db, Todo, tid, "待办")
    await close_todo(db, t)
    return {"ok": True}


@router.post("/todos/batch-delete")
async def batch_delete_todos(body: BatchIdsIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not is_admin(user):
        raise forbid("仅系统管理员可批量删除待办任务")
    tids = list(dict.fromkeys(int(i) for i in body.ids))
    if not tids:
        raise BizError("请先选择要删除的待办")
    rows = list((await db.scalars(select(Todo).where(Todo.id.in_(tids)))).all())
    deleted = await delete_todos(db, rows)
    return {"deleted": deleted}


@router.delete("/todos/{tid}")
async def remove_todo(tid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not is_admin(user):
        raise forbid("仅系统管理员可删除待办任务")
    t = await get_or_404(db, Todo, tid, "待办")
    await delete_todo(db, t)
    return {"ok": True}


async def _syncable_wecom_todos(db: AsyncSession, user: User, rows: list[Todo]) -> list[Todo]:
    """审核待办同时核对操作者与收件人。已办事项仍允许原参与人补绑并销项。"""
    reviews = {t for t in rows if t.state == "OPEN" and not t.is_notice
               and t.kind in ("APPROVE", "LINE_APPROVE")}
    plans: dict[tuple[str, str, int], ApprovalPlan] = {}
    if reviews:
        roster = await ApprovalRoster.load(db)
        req_ids = {t.ref_id for t in reviews if t.kind == "APPROVE" and t.ref_type == "req"}
        event_ids = {t.ref_id for t in reviews if t.kind == "LINE_APPROVE" and t.ref_type == "event"}
        if req_ids:
            stmt = select(Requisition.id, Requisition.user_id, Requisition.created_by,
                          Requisition.escalation, Requisition.logs).where(
                Requisition.id.in_(req_ids), Requisition.status == "PENDING",
            )
            for req in await db.execute(stmt):
                plan = requisition.review_plan(roster, req)
                if user.id in (req.user_id, req.created_by) or plan.capacity(user) or is_admin(user):
                    plans["APPROVE", "req", req.id] = plan
        if event_ids:
            stmt = ledger.pending_line_requests().where(Event.id.in_(event_ids))
            for event, line in await db.execute(stmt):
                plan = ledger.line_plan(roster, line, event)
                if user.id in (event.operator_id, line.holder_id) or plan.capacity(user) or is_admin(user):
                    plans["LINE_APPROVE", "event", event.id] = plan

    allowed = []
    for t in rows:
        if t in reviews:
            plan = plans.get((t.kind, t.ref_type, t.ref_id))
            if plan and ((t.level == 1 and t.user_id in plan.targets)
                         or (t.level == 2 and t.user_id == plan.escalated_to)):
                allowed.append(t)
        elif await _can_sync_other_todo(db, user, t):
            allowed.append(t)
    return allowed


async def _can_sync_other_todo(db: AsyncSession, user: User, t: Todo) -> bool:
    if restricted_alert(user, t):
        return False
    if t.user_id == user.id or is_admin(user):
        return True
    if t.ref_type == "req" and t.ref_id:
        r = await db.get(Requisition, t.ref_id)
        return bool(
            r and (user.id in (r.user_id, r.created_by, r.decided_by) or has_perm(user, "issue:view"))
        )
    if t.ref_type == "line" and t.ref_id:
        ln = await db.get(LedgerLine, t.ref_id)
        return bool(ln and await can_view_line(db, user, ln))
    if t.ref_type == "event" and t.ref_id:
        ev = await db.get(Event, t.ref_id)
        if not ev:
            return False
        if user.id in (ev.operator_id, ev.holder_id, ev.to_user_id):
            return True
        ln = await db.get(LedgerLine, ev.line_id)
        return bool(ln and await can_view_line(db, user, ln))
    if t.ref_type == "docrecon":
        return has_perm(user, "recon:view")
    if t.ref_type in ("erpline", "erpdoc"):
        return has_perm(user, "erp:view")
    if t.ref_type == "dictchange" and t.ref_id:
        dc = await _find_dict_change(db, t.ref_id)
        return bool(dc and (dc.get("requested_by") == user.id or has_perm(user, "dict:approve")))
    if t.ref_type == "user" and t.ref_id:
        vis = await visible_user_ids(db, user)
        return vis is None or t.ref_id in vis
    return False


@router.get("/wecom/jssdk/signature")
async def wecom_jssdk_signature(url: str, type: str = "both", user: User = Depends(current_user)):
    try:
        return await wecom.jssdk_signature(url, kind=type)
    except wecom.WeComError as e:
        raise BizError(str(e), 502)


@router.get("/wecom/todos/drafts")
async def wecom_todo_drafts(
    ids: str = "",
    ref_type: str = "",
    ref_id: int | None = None,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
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
        rows = list((await db.scalars(select(Todo).where(Todo.id.in_(parsed)).order_by(Todo.id))).all())
    elif ref_type.strip() and ref_id is not None:
        rows = list(
            (
                await db.scalars(
                    select(Todo).where(
                        Todo.ref_type == ref_type.strip(),
                        Todo.ref_id == ref_id,
                        Todo.state == "OPEN",
                        Todo.is_notice.is_(False),
                        Todo.wecom_todo_id.is_(None),
                    ).order_by(Todo.id)
                )
            ).all()
        )
    else:
        rows = list(
            (
                await db.scalars(
                    select(Todo).where(
                        Todo.user_id == user.id,
                        Todo.state == "OPEN",
                        Todo.is_notice.is_(False),
                        Todo.wecom_todo_id.is_(None),
                    ).order_by(Todo.id.desc()).limit(50)
                )
            ).all()
        )
    allowed = await _syncable_wecom_todos(db, user, rows)
    drafts, overflow_ids = await wecom.partition_todo_drafts(db, allowed)
    return {"enabled": True, "drafts": drafts, "fallback_todo_ids": overflow_ids}


class WeComTodoBindIn(BaseModel):
    todo_ids: list[int]
    wecom_todo_id: str


@router.post("/wecom/todos/bind")
async def wecom_todo_bind(body: WeComTodoBindIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    tids = list(dict.fromkeys(int(i) for i in (body.todo_ids or [])))[:500]
    if not tids:
        raise BizError("请指定要绑定的站内待办")
    rows = list((await db.scalars(select(Todo).where(Todo.id.in_(tids)).order_by(Todo.id))).all())
    if not rows:
        raise not_found("待办")
    if len(await _syncable_wecom_todos(db, user, rows)) != len(rows):
        raise forbid()
    return await wecom.bind_wecom_todo(db, rows, body.wecom_todo_id)


class WeComTodoFallbackIn(BaseModel):
    todo_ids: list[int]


@router.post("/wecom/todos/fallback")
async def wecom_todo_fallback(body: WeComTodoFallbackIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    tids = list(dict.fromkeys(int(i) for i in (body.todo_ids or [])))[:500]
    if not tids:
        return {"ok": True, "queued": 0}
    rows = list((await db.scalars(select(Todo).where(Todo.id.in_(tids)).order_by(Todo.id))).all())
    if not rows:
        return {"ok": True, "queued": 0}
    if len(await _syncable_wecom_todos(db, user, rows)) != len(rows):
        raise forbid()
    return await wecom.fallback_push_todos(db, rows)


async def _can_view_photo(db: AsyncSession, user: User, p: Photo) -> bool:
    if p.uploader_id == user.id or await visible_user_ids(db, user) is None:
        return True
    line_ids = set((await db.scalars(select(Event.line_id).where(func.json_contains(Event.photos, str(p.id)) == 1))).all())
    for l in (await db.scalars(select(LedgerLine).where(LedgerLine.id.in_(line_ids or {0})))).all():
        if await can_view_line(db, user, l):
            return True
    return False


@router.post("/photos")
async def upload_photo(file: UploadFile = File(...), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    p = await save_photo(db, user, await file.read())
    return {"id": p.id, "size": p.size}


@router.get("/photos/{pid}")
async def get_photo(pid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    p = await get_or_404(db, Photo, pid, "照片")
    if not await _can_view_photo(db, user, p):
        raise forbid("无权查看该照片")
    return FileResponse(settings.photo_dir / p.path, media_type="image/jpeg")


@router.get("/audit")
async def audit(limit: int = 200, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:audit")
    names = {u.id: u.name for u in (await db.scalars(select(User))).all()}
    return [
        {
            "id": a.id, "user": names.get(a.user_id), "method": a.method, "path": a.path,
            "status": a.status, "body": a.body, "ip": a.ip, "at": s(a.at),
        }
        for a in (await db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))).all()
    ]


@router.post("/admin/jobs/{name}")
async def run_job(name: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "sys:audit")
    fn = {
        "tick": jobs.tick, "quarter_hour": jobs.quarter_hour, "daily": jobs.daily,
        "quarterly": jobs.quarterly, "monthly": jobs.monthly,
    }.get(name)
    if not fn:
        raise not_found("任务")
    return await fn(db)

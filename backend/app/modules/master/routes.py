"""基础资料与数据字典模块路由：项目、物料（含金蝶同步）、库位、字典与字典变更审批。"""
from datetime import datetime

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...core.errors import BizError, not_found
from ...db.models import DictItem, LedgerLine, Location, Material, Project, Requisition, Todo, User
from ...platform.common import add_todo, close_todo_ids, close_todos, kv_set, users_with_role
from ...platform.k3cloud import K3Error
from ...platform.policies import has_perm, require_perm
from ...platform.queries import DICT_CHANGES_KEY, dict_changes_store
from ...schemas import BatchIdsIn
from .services import master_sync
from .services.master_import import import_master_xlsx

router = APIRouter(prefix="/api")


@router.get("/projects")
async def projects(q: str = "", include_closed: bool = False, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    stmt = select(Project).order_by(Project.code)
    if q:
        stmt = stmt.where(or_(Project.code.like(f"%{q}%"), Project.name.like(f"%{q}%")))
    if not include_closed:
        stmt = stmt.where(Project.closed.is_(False))
    rows = (await db.scalars(stmt.limit(200))).all()
    if not has_perm(user, "master:view"):
        return [{"id": p.id, "code": p.code, "name": p.name, "closed": p.closed} for p in rows]
    return [{"id": p.id, "code": p.code, "name": p.name, "closed": p.closed, "source": p.source} for p in rows]


class ProjectIn(BaseModel):
    code: str
    name: str
    closed: bool = False


async def _project_biz_refs(db: AsyncSession, pid: int) -> list[str]:
    checks = [
        ("领料申请", select(Requisition.id).where(Requisition.project_id == pid)),
        ("领用台账", select(LedgerLine.id).where(LedgerLine.project_id == pid)),
    ]
    return [label for label, stmt in checks if await db.scalar(stmt.limit(1)) is not None]


@router.post("/projects")
async def save_project(body: ProjectIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "master:edit")
    code = body.code.strip()
    name = body.name.strip()
    if not code:
        raise BizError("请填写项目编码")
    if len(code) > 64:
        raise BizError("项目编码不能超过 64 个字符")
    if not name:
        raise BizError("请填写项目名称")
    if len(name) > 255:
        raise BizError("项目名称不能超过 255 个字符")
    p = await db.scalar(select(Project).where(Project.code == code)) or Project(code=code)
    p.name, p.closed = name, body.closed
    db.add(p)
    await db.flush()
    return {"id": p.id}


@router.delete("/projects/{pid}")
async def delete_project(pid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "master:edit")
    p = await get_or_404(db, Project, pid, "项目")
    refs = await _project_biz_refs(db, p.id)
    if refs:
        raise BizError(f"该项目已有业务记录（{'、'.join(refs)}），无法删除，请改用「已结项」")
    await db.delete(p)
    await db.flush()
    return {"ok": True}


@router.post("/projects/batch-delete")
async def batch_delete_projects(body: BatchIdsIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "master:edit")
    pids = list(dict.fromkeys(body.ids))
    if not pids:
        raise BizError("请先选择要删除的项目")
    deleted = 0
    skipped: list[dict] = []
    for pid in pids:
        p = await db.get(Project, pid)
        if not p:
            continue
        refs = await _project_biz_refs(db, p.id)
        if refs:
            skipped.append({"id": p.id, "code": p.code, "name": p.name, "reason": f"已有业务记录（{'、'.join(refs)}）"})
            continue
        await db.delete(p)
        deleted += 1
    await db.flush()
    return {"deleted": deleted, "skipped": skipped}


@router.get("/materials")
async def materials(
    q: str = "",
    include_inactive: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    kw = (q or "").strip()
    if not kw:
        stmt = select(Material).order_by(Material.code)
        if not include_inactive:
            stmt = stmt.where(Material.active.is_(True))
        rows = list((await db.scalars(stmt.limit(200))).all())
    else:
        # 优先走编码前缀索引（ux_material_code，约 2ms），未满 200 条再补模糊匹配（跳过 ORDER BY 避免 20 万次随机回表）
        prefix_stmt = select(Material).where(Material.code.like(f"{kw}%")).order_by(Material.code).limit(200)
        if not include_inactive:
            prefix_stmt = prefix_stmt.where(Material.active.is_(True))
        prefix_rows = list((await db.scalars(prefix_stmt)).all())
        if len(prefix_rows) >= 200:
            rows = prefix_rows
        else:
            seen = {m.id for m in prefix_rows}
            like = f"%{kw}%"
            sub_stmt = select(Material).where(
                or_(Material.code.like(like), Material.name.like(like), Material.spec.like(like))
            )
            if not include_inactive:
                sub_stmt = sub_stmt.where(Material.active.is_(True))
            if seen:
                sub_stmt = sub_stmt.where(Material.id.not_in(seen))
            extra = list((await db.scalars(sub_stmt.limit(200 - len(prefix_rows)))).all())
            rows = sorted([*prefix_rows, *extra], key=lambda m: m.code)
    if not has_perm(user, "master:view"):
        return [{"id": m.id, "code": m.code, "name": m.name, "spec": m.spec, "unit": m.unit,
                 "active": m.active} for m in rows]
    return [
        {
            "id": m.id, "code": m.code, "name": m.name, "spec": m.spec, "unit": m.unit,
            "unit_price": s(m.unit_price), "category": m.category, "active": m.active,
            "erp_id": m.erp_id, "synced_at": s(m.synced_at),
        }
        for m in rows
    ]


class MaterialIn(BaseModel):
    code: str
    name: str
    spec: str | None = None
    unit: str
    unit_price: float | None = None
    category: str | None = None


@router.post("/materials")
async def save_material(body: MaterialIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "master:edit")
    m = await db.scalar(select(Material).where(Material.code == body.code.strip())) or Material(code=body.code.strip())
    m.name, m.spec, m.unit, m.unit_price, m.category = body.name, body.spec, body.unit, body.unit_price, body.category
    db.add(m)
    await db.flush()
    return {"id": m.id}


@router.post("/master/import/{kind}")
async def import_master(kind: str, file: UploadFile = File(...), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if kind not in ("project", "material"):
        raise not_found()
    return {"count": await import_master_xlsx(db, user, kind, await file.read())}


@router.get("/master/sync/status")
async def master_sync_status(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "master:view")
    return await master_sync.status(db)


@router.post("/master/sync/material")
async def master_sync_material(full: bool = False, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "master:edit")
    try:
        return await master_sync.sync_materials(db, full=full, commit_batches=True)
    except BizError:
        raise
    except Exception as e:
        message = await master_sync.record_failure(db, e)
        await db.commit()  # HTTP 错误会回滚当前请求，先保存本次失败记录与管理员待办。
        raise BizError(message, 502 if isinstance(e, K3Error) else 500) from None


@router.get("/locations")
async def locations(kind: str | None = None, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    stmt = select(Location).where(Location.active.is_(True)).order_by(Location.kind, Location.code)
    if kind:
        stmt = stmt.where(Location.kind == kind)
    rows = (await db.scalars(stmt)).all()
    return [{"id": l.id, "code": l.code, "name": l.name, "kind": l.kind} for l in rows]


class LocationIn(BaseModel):
    code: str
    name: str
    kind: str = "STOCK"
    active: bool = True


@router.post("/locations")
async def save_location(body: LocationIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "wh:location")
    if body.kind not in ("STOCK", "STATION", "SCRAP_BOX"):
        raise BizError("位置类型只能是库位 / 工位 / 报废箱")
    loc = await db.scalar(select(Location).where(Location.code == body.code.strip())) or Location(code=body.code.strip())
    loc.name, loc.kind, loc.active = body.name, body.kind, body.active
    db.add(loc)
    await db.flush()
    return {"id": loc.id}


@router.get("/dicts")
async def dicts(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    out: dict[str, list] = {}
    for d in (await db.scalars(select(DictItem).order_by(DictItem.dict_type, DictItem.sort, DictItem.code))).all():
        out.setdefault(d.dict_type, []).append(
            {"code": d.code, "name": d.name, "meaning": d.meaning, "active": d.active, "version": d.version}
        )
    return out


class DictChangeIn(BaseModel):
    dict_type: str
    action: str
    code: str
    name: str | None = None
    meaning: str | None = None
    reason: str


@router.get("/dict-changes")
async def dict_changes(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "master:view", "dict:approve", "dict:propose")
    items = sorted((await dict_changes_store(db))["items"], key=lambda x: x["id"], reverse=True)
    users = {u.id: u.name for u in (await db.scalars(select(User))).all()}
    return [
        {
            "id": c["id"], "dict_type": c["dict_type"], "action": c["action"], "code": c["code"],
            "name": c.get("name"), "reason": c["reason"], "status": c["status"],
            "requested_by": users.get(c["requested_by"]), "created_at": c.get("created_at"),
        }
        for c in items
    ]


async def sync_dict_approvals(db: AsyncSession) -> None:
    pending = {c["id"]: c for c in (await dict_changes_store(db))["items"] if c["status"] == "PENDING"}
    if not pending:
        return
    targets = {u.id for u in await users_with_role(db, "APPROVER") or await users_with_role(db, "ADMIN")}
    seen = set()
    stale = []
    for task in await db.scalars(select(Todo).where(
        Todo.kind == "DICT_APPROVE", Todo.ref_type == "dictchange", Todo.state == "OPEN",
        Todo.level == 1, Todo.ref_id.in_(pending.keys()),
    )):
        pair = (task.ref_id, task.user_id)
        if task.user_id not in targets or pair in seen:
            stale.append(task.id)
        else:
            seen.add(pair)
    await close_todo_ids(db, stale)
    for cid, c in pending.items():
        for uid in targets:
            if (cid, uid) not in seen:
                await add_todo(db, uid, "DICT_APPROVE",
                               f"字典变更待批准：{c['dict_type']} {c['action']} {c['code']}", "dictchange", cid,
                               created_at=datetime.fromisoformat(c["created_at"]) if c.get("created_at") else None)


@router.post("/dict-changes")
async def request_dict_change(body: DictChangeIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "dict:propose")
    if body.action not in ("ADD", "DISABLE", "RENAME"):
        raise BizError("只能新增、停用或改名，不允许删除")
    if not body.reason.strip():
        raise BizError("请填写变更原因")
    exists = await db.scalar(select(DictItem).where(DictItem.dict_type == body.dict_type, DictItem.code == body.code))
    if body.action == "ADD" and exists:
        raise BizError("编码已存在")
    if body.action != "ADD" and not exists:
        raise BizError("编码不存在")
    store = await dict_changes_store(db)
    cid = store["seq"] + 1
    store["seq"] = cid
    store["items"].append(
        {
            "id": cid,
            **body.model_dump(),
            "status": "PENDING",
            "requested_by": user.id,
            "decided_by": None,
            "created_at": clock.now().isoformat(sep=" "),
            "decided_at": None,
        }
    )
    await kv_set(db, DICT_CHANGES_KEY, store, updated_by=user.id)
    approvers = await users_with_role(db, "APPROVER") or await users_with_role(db, "ADMIN")
    for mgr in approvers:
        await add_todo(db, mgr.id, "DICT_APPROVE", f"字典变更待批准：{body.dict_type} {body.action} {body.code}", "dictchange", cid)
    return {"id": cid}


@router.post("/dict-changes/{cid}/decide")
async def decide_dict_change(cid: int, approve: bool, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "dict:approve")
    store = await dict_changes_store(db)
    c = next((x for x in store["items"] if x.get("id") == cid), None)
    if c is None:
        raise not_found("记录")
    if c["status"] != "PENDING":
        raise BizError("已处理")
    c["status"] = "APPROVED" if approve else "REJECTED"
    c["decided_by"] = user.id
    c["decided_at"] = clock.now().isoformat(sep=" ")
    await kv_set(db, DICT_CHANGES_KEY, store, updated_by=user.id)
    await close_todos(db, "dictchange", cid)
    if approve:
        item = await db.scalar(select(DictItem).where(DictItem.dict_type == c["dict_type"], DictItem.code == c["code"]))
        if c["action"] == "ADD":
            db.add(DictItem(dict_type=c["dict_type"], code=c["code"], name=c.get("name") or c["code"],
                            meaning=c.get("meaning"), sort=99))
        elif c["action"] == "DISABLE":
            item.active, item.version = False, item.version + 1
        else:
            item.name, item.version = c.get("name") or item.name, item.version + 1
    return {"ok": True}

"""基础资料与数据字典模块路由：项目、物料（含金蝶同步）、库位、字典与字典变更审批。"""
from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...api.serial import s
from ...core import clock
from ...core.errors import BizError, not_found
from ...db.models import DictItem, LedgerLine, Location, Material, Project, Requisition, User
from ...platform.common import add_todo, close_todos, kv_set, users_with_role
from ...platform.k3cloud import K3Error
from ...platform.policies import require_perm
from ...platform.queries import DICT_CHANGES_KEY, dict_changes_store
from ...schemas import BatchIdsIn
from .services import master_sync
from .services.master_import import import_master_xlsx

router = APIRouter(prefix="/api")


@router.get("/projects")
def projects(q: str = "", include_closed: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Project).order_by(Project.code)
    if q:
        stmt = stmt.where(or_(Project.code.like(f"%{q}%"), Project.name.like(f"%{q}%")))
    if not include_closed:
        stmt = stmt.where(Project.closed.is_(False))
    return [{"id": p.id, "code": p.code, "name": p.name, "closed": p.closed, "source": p.source}
            for p in db.scalars(stmt.limit(200))]


class ProjectIn(BaseModel):
    code: str
    name: str
    closed: bool = False


def _project_biz_refs(db: Session, pid: int) -> list[str]:
    checks = [
        ("领料申请", select(Requisition.id).where(Requisition.project_id == pid)),
        ("领用台账", select(LedgerLine.id).where(LedgerLine.project_id == pid)),
    ]
    return [label for label, stmt in checks if db.scalar(stmt.limit(1)) is not None]


@router.post("/projects")
def save_project(body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
    p = db.scalar(select(Project).where(Project.code == code)) or Project(code=code)
    p.name, p.closed = name, body.closed
    db.add(p)
    db.flush()
    return {"id": p.id}


@router.delete("/projects/{pid}")
def delete_project(pid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "master:edit")
    p = get_or_404(db, Project, pid, "项目")
    refs = _project_biz_refs(db, p.id)
    if refs:
        raise BizError(f"该项目已有业务记录（{'、'.join(refs)}），无法删除，请改用「已结项」")
    db.delete(p)
    db.flush()
    return {"ok": True}


@router.post("/projects/batch-delete")
def batch_delete_projects(body: BatchIdsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "master:edit")
    pids = list(dict.fromkeys(body.ids))
    if not pids:
        raise BizError("请先选择要删除的项目")
    deleted = 0
    skipped: list[dict] = []
    for pid in pids:
        p = db.get(Project, pid)
        if not p:
            continue
        refs = _project_biz_refs(db, p.id)
        if refs:
            skipped.append({"id": p.id, "code": p.code, "name": p.name, "reason": f"已有业务记录（{'、'.join(refs)}）"})
            continue
        db.delete(p)
        deleted += 1
    db.flush()
    return {"deleted": deleted, "skipped": skipped}


@router.get("/materials")
def materials(
    q: str = "",
    include_inactive: bool = False,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Material).order_by(Material.code)
    if q:
        stmt = stmt.where(or_(Material.code.like(f"%{q}%"), Material.name.like(f"%{q}%"), Material.spec.like(f"%{q}%")))
    if not include_inactive:
        stmt = stmt.where(Material.active.is_(True))
    return [
        {
            "id": m.id, "code": m.code, "name": m.name, "spec": m.spec, "unit": m.unit,
            "unit_price": s(m.unit_price), "category": m.category, "active": m.active,
            "erp_id": m.erp_id, "synced_at": s(m.synced_at),
        }
        for m in db.scalars(stmt.limit(200))
    ]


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
def import_master(kind: str, file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    if kind not in ("project", "material"):
        raise not_found()
    return {"count": import_master_xlsx(db, user, kind, file.file)}


@router.get("/master/sync/status")
def master_sync_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return master_sync.status(db)


@router.post("/master/sync/material")
def master_sync_material(full: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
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


@router.get("/dicts")
def dicts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    out: dict[str, list] = {}
    for d in db.scalars(select(DictItem).order_by(DictItem.dict_type, DictItem.sort, DictItem.code)):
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
def dict_changes(user: User = Depends(current_user), db: Session = Depends(get_db)):
    items = sorted(dict_changes_store(db)["items"], key=lambda x: x["id"], reverse=True)
    users = {u.id: u.name for u in db.scalars(select(User))}
    return [
        {
            "id": c["id"], "dict_type": c["dict_type"], "action": c["action"], "code": c["code"],
            "name": c.get("name"), "reason": c["reason"], "status": c["status"],
            "requested_by": users.get(c["requested_by"]), "created_at": c.get("created_at"),
        }
        for c in items
    ]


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
    store = dict_changes_store(db)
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
    kv_set(db, DICT_CHANGES_KEY, store, updated_by=user.id)
    for mgr in users_with_role(db, "MANAGER"):
        add_todo(db, mgr.id, "DICT_APPROVE", f"字典变更待批准：{body.dict_type} {body.action} {body.code}", "dictchange", cid)
    return {"id": cid}


@router.post("/dict-changes/{cid}/decide")
def decide_dict_change(cid: int, approve: bool, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "dict:approve")
    store = dict_changes_store(db)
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

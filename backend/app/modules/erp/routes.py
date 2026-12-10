"""ERP 单据镜像、金蝶同步与开单绑定路由。"""
from datetime import date

from fastapi import APIRouter, Body, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import ErpDoc, User
from ...platform.k3cloud import K3Error
from ...platform.policies import require_perm
from ..ledger import api as ledger_api
from ..recon import api as recon_api
from .serializers import erp_doc_out
from .services import doc_sync, erp as erpsvc

router = APIRouter(prefix="/api")


class ErpLineIn(BaseModel):
    line_no: int | None = None
    material_code: str
    qty: float
    unit_price: float | None = None
    project_code: str | None = None
    ref_line_no: int | None = None


class ErpDocIn(BaseModel):
    no: str
    doc_type: str
    doc_date: date
    posted: bool = False
    erp_doc_status: str | None = None
    erp_cancel_status: str | None = None
    erp_bill_type: str | None = None
    remark: str | None = None
    ref_doc_no: str | None = None
    lines: list[ErpLineIn]


@router.get("/erp/docs")
def list_docs(
    doc_type: str = "",
    q: str = "",
    erp_doc_status: str = "",
    posted: str = "",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "erp:view")
    stmt = select(ErpDoc).order_by(ErpDoc.id.desc()).limit(300)
    if doc_type:
        stmt = stmt.where(ErpDoc.doc_type == doc_type)
    if erp_doc_status:
        stmt = stmt.where(ErpDoc.erp_doc_status == erp_doc_status.strip().upper())
    if posted in ("1", "true", "True"):
        stmt = stmt.where(ErpDoc.posted.is_(True))
    elif posted in ("0", "false", "False"):
        stmt = stmt.where(ErpDoc.posted.is_(False))
    if q:
        stmt = stmt.where(or_(ErpDoc.no.like(f"%{q}%"), ErpDoc.remark.like(f"%{q}%")))
    return [erp_doc_out(db, d) for d in db.scalars(stmt)]


@router.post("/erp/docs")
def create_doc(body: ErpDocIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = erpsvc.save_doc(db, user, body.model_dump())
    recon_api.run(db)
    return erp_doc_out(db, doc)


@router.post("/erp/docs/import")
def import_docs(file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = erpsvc.import_docs_xlsx(db, user, file.file)
    recon_api.run(db)
    return {"count": n}


@router.post("/erp/docs/{did}/posted")
def set_posted(did: int, posted: bool, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = erpsvc.set_posted(db, user, get_or_404(db, ErpDoc, did, "单据"), posted)
    recon_api.run(db)
    return erp_doc_out(db, doc)


@router.post("/erp/docs/{did}/finance-approve")
def finance_approve(did: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = erpsvc.finance_approve(db, user, get_or_404(db, ErpDoc, did, "单据"))
    recon_api.run(db)
    return erp_doc_out(db, doc)


@router.post("/erp/docs/{did}/receive")
def receive(did: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return erp_doc_out(db, erpsvc.warehouse_receive(db, user, get_or_404(db, ErpDoc, did, "单据")))


@router.get("/erp/docs/sync/status")
def erp_doc_sync_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return doc_sync.status(db)


class DocAutoSyncIn(BaseModel):
    enabled: bool
    interval: int


@router.put("/erp/docs/sync/settings")
def erp_doc_sync_settings(body: DocAutoSyncIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "sys:sync_settings")
    doc_sync.save_auto_settings(db, user.id, body.enabled, body.interval)
    return doc_sync.status(db)


@router.post("/erp/docs/sync")
def erp_doc_sync(full: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "erp:manage")
    try:
        out = doc_sync.sync_docs(db, full=full)
    except NotImplementedError as e:
        raise BizError(str(e))
    except K3Error as e:
        raise BizError(str(e), 502)
    recon_api.run(db)
    return out


class FetchDocIn(BaseModel):
    no: str
    doc_type: str


@router.post("/erp/docs/fetch")
def erp_doc_fetch(body: FetchDocIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "erp:manage")
    if not settings.k3_enabled:
        raise BizError("未配置金蝶接口，请在「ERP 单据」手工录入或导入")
    try:
        doc = doc_sync.fetch_one(db, body.no, body.doc_type)
    except K3Error as e:
        raise BizError(str(e), 502)
    db.flush()
    return erp_doc_out(db, doc)


@router.get("/erp/suggestions")
def suggestions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "issue:view")
    return erpsvc.suggestions(db)


class BindIn(BaseModel):
    req_item_id: int
    erp_line_id: int


@router.post("/erp/bind")
def bind(body: BindIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = erpsvc.bind(db, user, body.req_item_id, body.erp_line_id)
    recon_api.run(db)
    return ledger_api.line_out(db, line, user)


class UnbindIn(BaseModel):
    reason: str = ""


@router.post("/erp/unbind/{lid}")
def unbind(
    lid: int,
    body: UnbindIn | None = Body(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    res = erpsvc.unbind(db, user, lid, body.reason if body else "")
    recon_api.run(db)
    return res

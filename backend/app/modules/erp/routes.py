"""ERP 单据镜像、金蝶同步与开单绑定路由。"""
import calendar
from datetime import date
import re

from fastapi import APIRouter, Body, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db, get_or_404
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import ErpDoc, ErpLine, LedgerLine, ReconDiff, User
from ...platform.k3cloud import K3Error
from ...platform.policies import has_perm, require_perm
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
    erp_doc_status: str = "C"
    erp_cancel_status: str = "A"
    erp_bill_type: str | None = None
    remark: str | None = None
    ref_doc_no: str | None = None
    lines: list[ErpLineIn]


class ErpStatusIn(BaseModel):
    erp_doc_status: str
    erp_cancel_status: str = "A"


@router.get("/erp/docs")
def list_docs(
    doc_type: str = "",
    q: str = "",
    erp_doc_status: str = "",
    posted: str = "",
    erp_approved: str = "",
    exclude_tz: bool = False,
    period: str = "",
    unbound_only: bool = False,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not (has_perm(user, "erp:view") or has_perm(user, "recon:view")):
        require_perm(user, "erp:view")
    stmt = select(ErpDoc).order_by(ErpDoc.id.desc())
    if doc_type:
        stmt = stmt.where(ErpDoc.doc_type == doc_type)
    if exclude_tz:
        stmt = stmt.where(ErpDoc.doc_type != "TZ")
    if erp_doc_status:
        stmt = stmt.where(ErpDoc.erp_doc_status == erp_doc_status.strip().upper())
    if posted in ("1", "true", "True"):
        stmt = stmt.where(ErpDoc.posted.is_(True))
    elif posted in ("0", "false", "False"):
        stmt = stmt.where(ErpDoc.posted.is_(False))
    if erp_approved in ("1", "true", "True", "0", "false", "False"):
        approved_expr = and_(
            ErpDoc.erp_doc_status == "C",
            or_(ErpDoc.erp_cancel_status.is_(None), ErpDoc.erp_cancel_status != "B"),
        )
        if erp_approved in ("1", "true", "True"):
            stmt = stmt.where(approved_expr)
        else:
            stmt = stmt.where(not_(approved_expr))
    if period:
        m_p = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", period.strip())
        if not m_p:
            raise BizError("月份格式应为 YYYY-MM，如 2026-11")
        y, mo = int(m_p.group(1)), int(m_p.group(2))
        stmt = stmt.where(ErpDoc.doc_date >= date(y, mo, 1), ErpDoc.doc_date <= date(y, mo, calendar.monthrange(y, mo)[1]))
    if unbound_only:
        bound_erp = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
        has_unbound = select(ErpLine.doc_id).where(ErpLine.qty > 0, ErpLine.id.not_in(bound_erp))
        stmt = stmt.where(ErpDoc.id.in_(has_unbound))
    if q:
        stmt = stmt.where(or_(ErpDoc.no.like(f"%{q}%"), ErpDoc.remark.like(f"%{q}%")))
    stmt = stmt.limit(300)
    docs = list(db.scalars(stmt))
    poster_ids = {d.posted_by for d in docs if d.posted_by}
    user_names = (
        dict(db.execute(select(User.id, User.name).where(User.id.in_(poster_ids))).all())
        if poster_ids else {}
    )
    doc_nos = [d.no for d in docs]
    open_diffs_by_doc = (
        dict(
            db.execute(
                select(ReconDiff.erp_doc_no, func.count())
                .where(ReconDiff.erp_doc_no.in_(doc_nos), ReconDiff.diff != 0, ReconDiff.state != "RESOLVED")
                .group_by(ReconDiff.erp_doc_no)
            ).all()
        )
        if doc_nos else {}
    )
    return [erp_doc_out(db, d, user_names=user_names, open_diffs_by_doc=open_diffs_by_doc) for d in docs]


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


class BatchPostedIn(BaseModel):
    doc_ids: list[int]
    posted: bool = True


@router.post("/erp/docs/posted-batch")
def set_posted_batch(body: BatchPostedIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    docs = erpsvc.set_posted_batch(db, user, body.doc_ids, body.posted)
    recon_api.run(db)
    return {"count": len(docs), "docs": [erp_doc_out(db, d) for d in docs]}


@router.post("/erp/docs/{did}/erp-status")
def set_erp_status(did: int, body: ErpStatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = erpsvc.set_erp_status(db, user, get_or_404(db, ErpDoc, did, "单据"), body.erp_doc_status, body.erp_cancel_status)
    recon_api.run(db)
    return erp_doc_out(db, doc)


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


class BindBatchIn(BaseModel):
    items: list[BindIn]


@router.post("/erp/bind")
def bind(body: BindIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    line = erpsvc.bind(db, user, body.req_item_id, body.erp_line_id)
    recon_api.run(db)
    return ledger_api.line_out(db, line, user)


@router.post("/erp/bind-batch")
def bind_batch(body: BindBatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pairs = [(x.req_item_id, x.erp_line_id) for x in body.items]
    lines = erpsvc.bind_batch(db, user, pairs)
    recon_api.run(db)
    return {"count": len(lines), "lines": [ledger_api.line_out(db, l, user) for l in lines]}


class UnbindIn(BaseModel):
    reason: str = ""


class UnbindBatchIn(BaseModel):
    line_ids: list[int]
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


@router.post("/erp/unbind-batch")
def unbind_batch(body: UnbindBatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    items = erpsvc.unbind_batch(db, user, body.line_ids, body.reason)
    recon_api.run(db)
    return {"ok": True, "count": len(items), "items": items}

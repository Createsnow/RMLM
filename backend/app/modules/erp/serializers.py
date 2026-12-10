"""ERP 单据输出序列化。"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...api.serial import s
from ...db.models import ErpDoc, LedgerLine, Material, ReconDiff, User
from ...platform.common import period_of
from ...platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ...platform.queries import period_closed


def erp_doc_out(
    db: Session,
    doc: ErpDoc,
    *,
    user_names: dict[int, str] | None = None,
    open_diffs_by_doc: dict[str, int] | None = None,
) -> dict:
    lines = []
    for ln in doc.lines:
        m = db.get(Material, ln.material_id)
        codes = list(
            db.scalars(
                select(LedgerLine.code)
                .where(LedgerLine.erp_line_id == ln.id, LedgerLine.level == 1)
                .order_by(LedgerLine.id)
            )
        )
        bound = "、".join(codes) if codes else None
        lines.append({
            "id": ln.id, "line_no": ln.line_no, "material_code": m.code, "material": m.name, "spec": m.spec,
            "unit": m.unit, "qty": s(ln.qty), "unit_price": s(ln.unit_price), "project_code": ln.project_code,
            "ref_line_no": ln.ref_line_no, "bound_line": bound,
        })
    if doc.posted_by:
        if user_names is not None:
            posted_by_name = user_names.get(doc.posted_by)
        else:
            u = db.get(User, doc.posted_by)
            posted_by_name = u.name if u else None
    else:
        posted_by_name = None
    if open_diffs_by_doc is not None:
        open_diff_cnt = int(open_diffs_by_doc.get(doc.no, 0))
    else:
        open_diff_cnt = int(
            db.scalar(
                select(func.count())
                .select_from(ReconDiff)
                .where(ReconDiff.erp_doc_no == doc.no, ReconDiff.diff != 0, ReconDiff.state != "RESOLVED")
            )
            or 0
        )
    return {
        "id": doc.id, "no": doc.no, "doc_type": doc.doc_type, "doc_date": s(doc.doc_date),
        "period": period_of(doc.doc_date),
        "period_closed": period_closed(db, doc.doc_date),
        "posted": doc.posted,
        "posted_by_id": doc.posted_by,
        "posted_by": posted_by_name,
        "posted_at": s(doc.posted_at),
        "open_diff_count": open_diff_cnt,
        "erp_doc_status": doc.erp_doc_status,
        "erp_doc_status_name": DOC_STATUS_NAMES.get(doc.erp_doc_status, doc.erp_doc_status) if doc.erp_doc_status else None,
        "erp_cancel_status": doc.erp_cancel_status,
        "erp_cancel_status_name": CANCEL_STATUS_NAMES.get(doc.erp_cancel_status, doc.erp_cancel_status) if doc.erp_cancel_status else None,
        "erp_bill_type": doc.erp_bill_type,
        "erp_modified_at": s(doc.erp_modified_at),
        "erp_approved": doc.erp_approved,
        "remark": doc.remark, "ref_doc_no": doc.ref_doc_no, "finance_approved": doc.finance_approved,
        "received": doc.received, "received_at": s(doc.received_at), "source": doc.source, "lines": lines,
    }

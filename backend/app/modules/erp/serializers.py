"""ERP 单据输出序列化。"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.serial import s
from ...db.models import ErpDoc, LedgerLine, Material


def erp_doc_out(db: Session, doc: ErpDoc) -> dict:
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
            "id": ln.id, "line_no": ln.line_no, "material_code": m.code, "material": m.name, "unit": m.unit,
            "qty": s(ln.qty), "unit_price": s(ln.unit_price), "project_code": ln.project_code,
            "ref_line_no": ln.ref_line_no, "bound_line": bound,
        })
    return {
        "id": doc.id, "no": doc.no, "doc_type": doc.doc_type, "doc_date": s(doc.doc_date), "posted": doc.posted,
        "remark": doc.remark, "ref_doc_no": doc.ref_doc_no, "finance_approved": doc.finance_approved,
        "received": doc.received, "received_at": s(doc.received_at), "source": doc.source, "lines": lines,
    }

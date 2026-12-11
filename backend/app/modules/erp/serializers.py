"""ERP 单据输出序列化。"""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.serial import s
from ...db.models import ErpDoc, ErpLine, LedgerLine, Material, ReconDiff, User
from ...platform.common import period_of
from ...platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ...platform.queries import period_closed


async def erp_doc_out(
    db: AsyncSession,
    doc: ErpDoc,
    *,
    user_names: dict[int, str] | None = None,
    open_diffs_by_doc: dict[str, int] | None = None,
) -> dict:
    lines = []
    doc_lines = list((await db.scalars(select(ErpLine).where(ErpLine.doc_id == doc.id).order_by(ErpLine.line_no, ErpLine.id))).all())
    for ln in doc_lines:
        m = await db.get(Material, ln.material_id)
        codes = list(
            (
                await db.scalars(
                    select(LedgerLine.code)
                    .where(LedgerLine.erp_line_id == ln.id, LedgerLine.level == 1)
                    .order_by(LedgerLine.id)
                )
            ).all()
        )
        bound = "、".join(codes) if codes else None
        lines.append({
            "id": ln.id, "line_no": ln.line_no, "material_code": m.code, "material": m.name, "spec": m.spec,
            "unit": m.unit, "qty": s(ln.qty), "unit_price": s(ln.unit_price), "project_code": ln.project_code,
            "ref_line_no": ln.ref_line_no, "bound_line": bound,
        })
    async def uname(uid: int | None) -> str | None:
        if not uid:
            return None
        if user_names is not None:
            return user_names.get(uid)
        u = await db.get(User, uid)
        return u.name if u else None

    posted_by_name = await uname(doc.posted_by)
    received_by_name = await uname(doc.received_by)
    finance_by_name = await uname(doc.finance_by)
    if open_diffs_by_doc is not None:
        open_diff_cnt = int(open_diffs_by_doc.get(doc.no, 0))
    else:
        open_diff_cnt = int(
            await db.scalar(
                select(func.count())
                .select_from(ReconDiff)
                .where(ReconDiff.erp_doc_no == doc.no, ReconDiff.diff != 0, ReconDiff.state != "RESOLVED")
            )
            or 0
        )
    return {
        "id": doc.id, "no": doc.no, "doc_type": doc.doc_type, "doc_date": s(doc.doc_date),
        "period": period_of(doc.doc_date),
        "period_closed": await period_closed(db, doc.doc_date),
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
        "finance_by": finance_by_name,
        "received": doc.received, "received_by": received_by_name, "received_at": s(doc.received_at),
        "source": doc.source, "lines": lines,
    }

"""ERP 单据输出序列化。"""
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.serial import s
from ...db.models import ErpDoc, ErpLine, LedgerLine, Material, ReconDiff, User
from ...platform.common import D, period_of
from ...platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ...platform.queries import doc_source_scopes, downstream_docs_by_ll_lines, live_alloc_by_erp_line, period_closed


async def erp_doc_out(
    db: AsyncSession,
    doc: ErpDoc,
    *,
    user_names: dict[int, str] | None = None,
    open_diffs_by_doc: dict[str, int] | None = None,
    doc_lines_override: list[ErpLine] | None = None,
    source_scope: dict | None = None,
    downstream_by_line: dict[int, list[dict]] | None = None,
    alloc_by_line: dict[int, Decimal] | None = None,
    materials_by_id: dict[int, Material] | None = None,
    bound_codes_by_line: dict[int, list[str]] | None = None,
    closed_periods: set[str] | None = None,
) -> dict:
    doc_lines = (
        doc_lines_override
        if doc_lines_override is not None
        else list((await db.scalars(select(ErpLine).where(ErpLine.doc_id == doc.id).order_by(ErpLine.line_no, ErpLine.id))).all())
    )
    if doc.doc_type in ("TL", "BF"):
        if alloc_by_line is None:
            alloc_by_line = await live_alloc_by_erp_line(db, [ln.id for ln in doc_lines])
        if source_scope is None:
            scopes = await doc_source_scopes(db, [doc], {doc.id: doc_lines}, alloc_by_line)
            source_scope = scopes[doc.id]
        line_sources = source_scope.get("line_sources") or {}
    else:
        if source_scope is None and doc.doc_type in ("LL", "AB") and doc.source == "API_REF":
            scopes = await doc_source_scopes(db, [doc], {doc.id: doc_lines})
            source_scope = scopes[doc.id]
        source_scope = source_scope or {
            "src_scope": "NONE",
            "history_source_only": False,
            "src_bill_nos": [],
            "src_doc_synced": False,
            "in_history_baseline": False,
            "line_sources": {},
        }
        line_sources = {}
        if doc.doc_type in ("LL", "AB") and downstream_by_line is None:
            downstream_by_line = await downstream_docs_by_ll_lines(db, doc_lines, {doc.id: doc})

    downstream_by_line = downstream_by_line or {}
    alloc_by_line = alloc_by_line or {}
    downstream_doc_ids: set[int] = set()

    lines = []
    bound_line_count = 0
    total_qty = D(0)
    alloc_total = D(0)
    unalloc_total = D(0)
    for ln in doc_lines:
        m = materials_by_id.get(ln.material_id) if materials_by_id is not None else None
        if m is None:
            m = await db.get(Material, ln.material_id)
        if bound_codes_by_line is not None:
            codes = bound_codes_by_line.get(ln.id, [])
        else:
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
        if bound:
            bound_line_count += 1
        total_qty += D(ln.qty)
        sinfo = line_sources.get(ln.id)
        down_list = downstream_by_line.get(ln.id, [])
        for it in down_list:
            downstream_doc_ids.add(it["doc_id"])
        row = {
            "id": ln.id, "line_no": ln.line_no, "material_code": m.code, "material": m.name, "spec": m.spec,
            "unit": m.unit, "qty": s(ln.qty), "unit_price": s(ln.unit_price), "project_code": ln.project_code,
            "ref_line_no": ln.ref_line_no, "bound_line": bound,
            "erp_entry_id": ln.erp_entry_id,
            "src_bill_type": ln.src_bill_type,
            "src_bill_no": ln.src_bill_no,
            "src_entry_id": ln.src_entry_id,
        }
        if doc.doc_type in ("TL", "BF"):
            alloc_q = D(alloc_by_line.get(ln.id, 0))
            unalloc_q = max(D(0), D(ln.qty) - alloc_q)
            alloc_total += alloc_q
            unalloc_total += unalloc_q
            row.update({
                "src_scope": sinfo["src_scope"] if sinfo else "NONE",
                "src_doc_synced": bool(sinfo and sinfo.get("src_doc_synced")),
                "in_history_baseline": bool(sinfo and sinfo.get("in_history_baseline")),
                "src_doc_id": sinfo.get("src_doc_id") if sinfo else None,
                "src_line_no": sinfo.get("src_line_no") if sinfo else None,
                "src_ledger_lines": sinfo.get("ledger_lines") if sinfo else [],
                "allocated_qty": s(alloc_q),
                "unallocated_qty": s(unalloc_q),
            })
        elif doc.doc_type in ("LL", "AB"):
            row["downstream_docs"] = down_list
        lines.append(row)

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
    doc_period = period_of(doc.doc_date)
    is_closed = (doc_period in closed_periods) if closed_periods is not None else await period_closed(db, doc.doc_date)
    return {
        "id": doc.id, "no": doc.no, "doc_type": doc.doc_type, "doc_date": s(doc.doc_date),
        "period": doc_period,
        "period_closed": is_closed,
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
        "source": doc.source,
        "src_scope": source_scope["src_scope"],
        "history_source_only": bool(source_scope["history_source_only"]),
        "src_bill_nos": source_scope["src_bill_nos"],
        "src_doc_synced": bool(source_scope.get("src_doc_synced")),
        "in_history_baseline": bool(source_scope["in_history_baseline"]),
        "downstream_count": len(downstream_doc_ids),
        "bound_line_count": bound_line_count,
        "total_qty": s(total_qty),
        "allocated_qty": s(alloc_total) if doc.doc_type in ("TL", "BF") else None,
        "unallocated_qty": s(unalloc_total) if doc.doc_type in ("TL", "BF") else None,
        "lines": lines,
    }

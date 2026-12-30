"""ERP 单据输出序列化。"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.serial import s
from ...db.models import DocRecon, ErpDoc, ErpLine, LedgerLine, Material, User
from ...platform.common import D, period_of
from ...platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ...platform.queries import (
    doc_source_scopes, downstream_docs_by_ll_lines, live_alloc_by_erp_line, managed_recon_doc_ids, period_closed,
)
from ..recon import api as recon_api


async def erp_doc_out(
    db: AsyncSession,
    doc: ErpDoc,
    *,
    user_names: dict[int, str] | None = None,
    recon_by_doc: dict[int, DocRecon] | None = None,
    recon_in_scope: bool | None = None,
    doc_lines_override: list[ErpLine] | None = None,
    source_scope: dict | None = None,
    downstream_by_line: dict[int, list[dict]] | None = None,
    alloc_by_line: dict[int, Decimal] | None = None,
    materials_by_id: dict[int, Material] | None = None,
    bound_lines: dict[int, list[dict]] | None = None,
    closed_periods: set[str] | None = None,
    compact: bool = False,
) -> dict:
    doc_lines = (
        doc_lines_override
        if doc_lines_override is not None
        else list((await db.scalars(select(ErpLine).where(ErpLine.doc_id == doc.id).order_by(ErpLine.line_no, ErpLine.id))).all())
    )
    if doc.doc_type == "TL":
        if alloc_by_line is None:
            alloc_by_line = await live_alloc_by_erp_line(db, [ln.id for ln in doc_lines])
        if source_scope is None:
            scopes = await doc_source_scopes(
                db, [doc], {doc.id: doc_lines}, alloc_by_line, include_requisition_links=True
            )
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

    if compact and doc.doc_type == "TL":
        lines = []
        total_qty = D(0)
        alloc_total = D(0)
        unalloc_total = D(0)
        for ln in doc_lines:
            m = materials_by_id.get(ln.material_id) if materials_by_id is not None else None
            if m is None:
                m = await db.get(Material, ln.material_id)
            sinfo = line_sources.get(ln.id)
            qty_d = D(ln.qty)
            alloc_q = D(alloc_by_line.get(ln.id, 0))
            unalloc_q = max(D(0), qty_d - alloc_q)
            total_qty += qty_d
            alloc_total += alloc_q
            unalloc_total += unalloc_q
            lines.append({
                "id": ln.id,
                "line_no": ln.line_no,
                "material_code": m.code,
                "material": m.name,
                "spec": m.spec,
                "unit": m.unit,
                "qty": s(ln.qty),
                "src_bill_no": ln.src_bill_no,
                "src_entry_id": ln.src_entry_id,
                "src_line_no": sinfo.get("src_line_no") if sinfo else None,
                "allocated_qty": s(alloc_q),
                "unallocated_qty": s(unalloc_q),
            })
        return {
            "id": doc.id,
            "no": doc.no,
            "doc_type": doc.doc_type,
            "doc_date": s(doc.doc_date),
            "erp_doc_status": doc.erp_doc_status,
            "erp_doc_status_name": DOC_STATUS_NAMES.get(doc.erp_doc_status, doc.erp_doc_status) if doc.erp_doc_status else None,
            "erp_cancel_status": doc.erp_cancel_status,
            "erp_approved": doc.erp_approved,
            "remark": doc.remark,
            "received": doc.received,
            "src_scope": source_scope["src_scope"],
            "linked_to_requisition": source_scope["linked_to_requisition"],
            "history_source_only": bool(source_scope["history_source_only"]),
            "src_bill_nos": source_scope["src_bill_nos"],
            "in_history_baseline": bool(source_scope["in_history_baseline"]),
            "total_qty": s(total_qty),
            "allocated_qty": s(alloc_total),
            "unallocated_qty": s(unalloc_total),
            "lines": lines,
        }

    lines = []
    bound_line_count = 0
    total_qty = D(0)
    alloc_total = D(0)
    unalloc_total = D(0)
    for ln in doc_lines:
        m = materials_by_id.get(ln.material_id) if materials_by_id is not None else None
        if m is None:
            m = await db.get(Material, ln.material_id)
        if bound_lines is not None:
            bindings = bound_lines.get(ln.id, [])
        else:
            result = await db.execute(
                select(LedgerLine.id, LedgerLine.code, LedgerLine.requisition_id)
                .where(LedgerLine.erp_line_id == ln.id, LedgerLine.level == 1)
                .order_by(LedgerLine.id)
            )
            bindings = [dict(row) for row in result.mappings()]
        bound = "、".join(item["code"] for item in bindings) or None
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
            "bound_line": bound,
            "erp_entry_id": ln.erp_entry_id,
            "src_bill_type": ln.src_bill_type,
            "src_bill_no": ln.src_bill_no,
            "src_entry_id": ln.src_entry_id,
        }
        if doc.doc_type == "TL":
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
            row["bound_lines"] = bindings
            row["downstream_docs"] = down_list
        lines.append(row)

    async def uname(uid: int | None) -> str | None:
        if not uid:
            return None
        if user_names is not None:
            return user_names.get(uid)
        u = await db.get(User, uid)
        return u.name if u else None

    received_by_name = await uname(doc.received_by)
    if recon_in_scope is None:
        recon_in_scope = doc.doc_type in ("LL", "AB") and (
            await db.scalar(managed_recon_doc_ids().where(ErpLine.doc_id == doc.id))
        ) is not None
    if not recon_in_scope:
        rec = None
    elif recon_by_doc is not None:
        rec = recon_by_doc.get(doc.id)
    else:
        rec = await db.scalar(select(DocRecon).where(DocRecon.erp_doc_id == doc.id))
    open_diff_cnt = int(rec.issue_count) if (rec and rec.state != "CLOSED") else 0
    doc_period = period_of(doc.doc_date)
    is_closed = (doc_period in closed_periods) if closed_periods is not None else await period_closed(db, doc.doc_date)
    return {
        "id": doc.id, "no": doc.no, "doc_type": doc.doc_type, "doc_date": s(doc.doc_date),
        "period": doc_period,
        "period_closed": is_closed,
        "open_diff_count": open_diff_cnt,
        "recon_in_scope": recon_in_scope,
        "recon_state": rec.state if rec else None,
        "recon_state_name": recon_api.STATE_NAMES.get(rec.state, rec.state) if rec else None,
        "recon_check_status": rec.check_status if rec else None,
        "recon_check_status_name": recon_api.CHECK_STATUS_NAMES.get(rec.check_status, rec.check_status) if rec else None,
        "erp_doc_status": doc.erp_doc_status,
        "erp_doc_status_name": DOC_STATUS_NAMES.get(doc.erp_doc_status, doc.erp_doc_status) if doc.erp_doc_status else None,
        "erp_cancel_status": doc.erp_cancel_status,
        "erp_cancel_status_name": CANCEL_STATUS_NAMES.get(doc.erp_cancel_status, doc.erp_cancel_status) if doc.erp_cancel_status else None,
        "erp_bill_type": doc.erp_bill_type,
        "erp_modified_at": s(doc.erp_modified_at),
        "erp_approved": doc.erp_approved,
        "remark": doc.remark,
        "received": doc.received, "received_by": received_by_name, "received_at": s(doc.received_at),
        "source": doc.source,
        "src_scope": source_scope["src_scope"],
        **({"linked_to_requisition": source_scope["linked_to_requisition"]} if doc.doc_type == "TL" else {}),
        "history_source_only": bool(source_scope["history_source_only"]),
        "src_bill_nos": source_scope["src_bill_nos"],
        "src_doc_synced": bool(source_scope.get("src_doc_synced")),
        "in_history_baseline": bool(source_scope["in_history_baseline"]),
        "downstream_count": len(downstream_doc_ids),
        "bound_line_count": bound_line_count,
        "total_qty": s(total_qty),
        "allocated_qty": s(alloc_total) if doc.doc_type == "TL" else None,
        "unallocated_qty": s(unalloc_total) if doc.doc_type == "TL" else None,
        "lines": lines,
    }

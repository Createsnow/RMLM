"""领料申请输出序列化。"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.serial import s
from ...core.config import settings
from ...db.models import ErpDoc, ErpLine, Event, LedgerLine, Material, Project, Requisition, User
from ...platform.common import D
from ...platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ...platform.policies import has_perm
from .services import requisition as reqsvc


async def req_out(db: AsyncSession, r: Requisition, viewer: User | None = None, detail: bool = False) -> dict:
    user_cache: dict[int, str | None] = {}

    async def users(uid: int | None) -> str | None:
        if not uid:
            return None
        if uid not in user_cache:
            u = await db.get(User, uid)
            user_cache[uid] = u.name if u else None
        return user_cache[uid]

    p = await db.get(Project, r.project_id)
    has_lines = await reqsvc.has_lines(db, r)
    can_unbind_perm = viewer is not None and has_perm(viewer, "issue:unbind")
    over_pct = Decimal(settings.over_issue_pct)

    d = {
        "id": r.id, "no": r.no, "user_id": r.user_id, "user": await users(r.user_id), "created_by_id": r.created_by,
        "created_by": await users(r.created_by), "project_id": r.project_id,
        "project": p.code, "project_name": p.name, "customer_code": r.customer_code, "reason_code": r.reason_code,
        "remark": r.remark, "expected_return": s(r.expected_return), "long_cycle": r.long_cycle,
        "long_cycle_months": r.long_cycle_months,
        "status": r.status, "has_lines": has_lines, "passed_first_node": reqsvc.passed_first_node(r),
        "approver": await users(r.approver_id),
        "escalated_to": await users(r.escalated_to_id),
        "escalation": r.escalation, "decided_by": await users(r.decided_by), "decided_as": r.decided_as,
        "decided_at": s(r.decided_at), "decision_note": r.decision_note,
        "issue_claimed_by_id": r.issue_claimed_by, "issue_claimed_by": await users(r.issue_claimed_by),
        "issue_claimed_at": s(r.issue_claimed_at),
        "returned_by": await users(r.returned_by), "returned_at": s(r.returned_at), "return_note": r.return_note,
        "created_at": s(r.created_at),
    }

    erp_line_cache: dict[int, ErpLine | None] = {}
    erp_doc_cache: dict[int, ErpDoc | None] = {}
    bound_docs_map: dict[int, dict] = {}

    async def get_erp_line(eid: int | None) -> ErpLine | None:
        if not eid:
            return None
        if eid not in erp_line_cache:
            erp_line_cache[eid] = await db.get(ErpLine, eid)
        return erp_line_cache[eid]

    async def get_erp_doc(did: int | None) -> ErpDoc | None:
        if not did:
            return None
        if did not in erp_doc_cache:
            erp_doc_cache[did] = await db.get(ErpDoc, did)
        return erp_doc_cache[did]

    d["items"] = []
    issued_item_count = 0
    partial_item_count = 0
    unsigned_line_count = 0
    all_items_done = True

    for it in r.items:
        m = await db.get(Material, it.material_id)
        lines = list(
            (
                await db.scalars(
                    select(LedgerLine)
                    .where(LedgerLine.req_item_id == it.id, LedgerLine.level == 1)
                    .order_by(LedgerLine.id)
                )
            ).all()
        )
        seen_erp_ids: set[int] = set()
        issued = D(0)
        line_rows = []
        for l in lines:
            eln = await get_erp_line(l.erp_line_id)
            doc = await get_erp_doc(eln.doc_id) if eln else None
            if eln and eln.id not in seen_erp_ids:
                seen_erp_ids.add(eln.id)
                issued += D(eln.qty)
            can_unbind = bool(
                can_unbind_perm and l.level == 1 and not l.signed and not l.voided
                and await db.scalar(select(Event.id).where(Event.line_id == l.id).limit(1)) is None
            )
            if not l.signed and not l.voided:
                unsigned_line_count += 1
            status_name = (
                DOC_STATUS_NAMES.get(doc.erp_doc_status, doc.erp_doc_status)
                if doc and doc.erp_doc_status else None
            )
            cancel_name = (
                CANCEL_STATUS_NAMES.get(doc.erp_cancel_status, doc.erp_cancel_status)
                if doc and doc.erp_cancel_status else None
            )
            line_rows.append({
                "id": l.id,
                "code": l.code,
                "qty": s(l.qty),
                "signed": l.signed,
                "signed_at": s(l.signed_at),
                "voided": l.voided,
                "erp_line_id": l.erp_line_id,
                "erp_doc_id": doc.id if doc else None,
                "erp_doc_no": doc.no if doc else None,
                "erp_doc_type": doc.doc_type if doc else None,
                "erp_doc_date": s(doc.doc_date) if doc else None,
                "erp_line_no": eln.line_no if eln else None,
                "erp_doc_status": doc.erp_doc_status if doc else None,
                "erp_doc_status_name": status_name,
                "erp_cancel_status": doc.erp_cancel_status if doc else None,
                "erp_cancel_status_name": cancel_name,
                "erp_approved": doc.erp_approved if doc else None,
                "posted": doc.posted if doc else None,
                "can_unbind": can_unbind,
            })
            if doc is not None:
                entry = bound_docs_map.get(doc.id)
                if entry is None:
                    entry = {
                        "id": doc.id,
                        "no": doc.no,
                        "doc_type": doc.doc_type,
                        "doc_date": s(doc.doc_date),
                        "erp_doc_status": doc.erp_doc_status,
                        "erp_doc_status_name": status_name,
                        "erp_cancel_status": doc.erp_cancel_status,
                        "erp_cancel_status_name": cancel_name,
                        "erp_approved": doc.erp_approved,
                        "posted": doc.posted,
                        "remark": doc.remark,
                        "_erp_line_ids": set(),
                        "line_count": 0,
                        "signed_count": 0,
                        "unbindable_line_ids": [],
                        "items": [],
                    }
                    bound_docs_map[doc.id] = entry
                if eln is not None:
                    entry["_erp_line_ids"].add(eln.id)
                entry["line_count"] += 1
                if l.signed:
                    entry["signed_count"] += 1
                if can_unbind:
                    entry["unbindable_line_ids"].append(l.id)
                entry["items"].append({
                    "line_id": l.id,
                    "line_code": l.code,
                    "erp_line_no": eln.line_no if eln else None,
                    "material_code": m.code,
                    "material": m.name,
                    "qty": s(l.qty),
                    "unit": m.unit,
                    "signed": l.signed,
                    "can_unbind": can_unbind,
                })

        item_qty = D(it.qty)
        item_limit = D(item_qty * (1 + over_pct / 100))
        item_done = issued >= item_qty
        if item_done:
            issued_item_count += 1
        else:
            all_items_done = False
            if issued > 0:
                partial_item_count += 1
        remaining = D(0) if item_done else max(D(0), item_qty - issued)
        max_remaining = D(0) if item_done else max(D(0), item_limit - issued)

        d["items"].append({
            "id": it.id, "material_id": m.id, "material_code": m.code, "material": m.name,
            "spec": m.spec, "unit": m.unit, "qty": s(it.qty), "unit_price": s(m.unit_price),
            "issued_qty": s(issued),
            "remaining_qty": s(remaining),
            "max_remaining_qty": s(max_remaining),
            "issue_done": item_done,
            "lines": line_rows,
        })

    bound_docs = []
    for doc_id in sorted(bound_docs_map):
        entry = bound_docs_map[doc_id]
        erp_line_ids = entry.pop("_erp_line_ids")
        entry["erp_line_count"] = len(erp_line_ids)
        bound_docs.append(entry)

    d["issue_done"] = bool(r.status != "APPROVED" or all_items_done)
    d["total_item_count"] = len(d["items"])
    d["issued_item_count"] = issued_item_count
    d["partial_item_count"] = partial_item_count
    d["unsigned_line_count"] = unsigned_line_count
    d["bound_docs"] = bound_docs

    if viewer is not None:
        d["can_approve"] = r.status == "PENDING" and await reqsvc.approver_capacity(db, viewer, r) is not None
        d["can_cancel"] = await reqsvc.can_cancel(db, viewer, r)
        d["can_edit"] = await reqsvc.can_edit(db, viewer, r)
        d["can_delete"] = await reqsvc.can_delete(db, viewer, r)
        d["can_claim_issue"] = await reqsvc.can_claim_issue(db, viewer, r)
        d["can_release_issue"] = await reqsvc.can_release_issue(db, viewer, r)
        d["can_bind_issue"] = await reqsvc.can_bind_issue(db, viewer, r)
        d["can_return_req"] = await reqsvc.can_return_req(db, viewer, r)
    if detail:
        d["logs"] = [{
            "id": lg.get("id", idx),
            "action": lg["action"],
            "action_name": reqsvc.REQ_LOG_ACTIONS.get(lg["action"], lg["action"]),
            "operator": await users(lg.get("operator_id")) or "系统",
            "note": lg.get("note"),
            "snapshot": lg.get("snapshot"),
            "created_at": lg.get("created_at"),
        } for idx, lg in enumerate(r.logs or [], start=1)]
    return d

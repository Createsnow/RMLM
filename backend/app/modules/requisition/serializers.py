"""领料申请输出序列化。"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ...api.serial import s
from ...core import clock
from ...core.config import settings
from ...db.models import Delegate, ErpDoc, ErpLine, Event, LedgerLine, Material, Project, Requisition, User
from ...platform.common import D
from ...platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ...platform.policies import admin_bypasses_sod, has_perm, is_admin
from .services import requisition as reqsvc


async def req_out(
    db: AsyncSession,
    r: Requisition,
    viewer: User | None = None,
    detail: bool = False,
    *,
    ctx: dict | None = None,
) -> dict:
    user_cache: dict[int, str | None] = ctx["users"] if ctx is not None else {}

    async def users(uid: int | None) -> str | None:
        if not uid:
            return None
        if uid not in user_cache:
            u = await db.get(User, uid)
            user_cache[uid] = u.name if u else None
        return user_cache[uid]

    p = ctx["projs"][r.project_id] if ctx is not None else await db.get(Project, r.project_id)
    has_lines = (r.id in ctx["reqs_with_lines"]) if ctx is not None else await reqsvc.has_lines(db, r)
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

    erp_line_cache: dict[int, ErpLine | None] = ctx["erp_lines"] if ctx is not None else {}
    erp_doc_cache: dict[int, ErpDoc | None] = ctx["erp_docs"] if ctx is not None else {}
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
        m = ctx["mats"][it.material_id] if ctx is not None else await db.get(Material, it.material_id)
        if ctx is not None:
            lines = ctx["lines_by_item"].get(it.id, [])
        else:
            lines = list(
                (
                    await db.scalars(
                        select(LedgerLine)
                        .options(noload(LedgerLine.events))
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
            if can_unbind_perm and l.level == 1 and not l.signed and not l.voided:
                if ctx is not None:
                    has_ev = l.id in ctx["lines_with_events"]
                else:
                    has_ev = await db.scalar(select(Event.id).where(Event.line_id == l.id).limit(1)) is not None
                can_unbind = not has_ev
            else:
                can_unbind = False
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

    issue_done_val = bool(r.status != "APPROVED" or all_items_done)
    d["issue_done"] = issue_done_val
    d["total_item_count"] = len(d["items"])
    d["issued_item_count"] = issued_item_count
    d["partial_item_count"] = partial_item_count
    d["unsigned_line_count"] = unsigned_line_count
    d["bound_docs"] = bound_docs

    if viewer is not None:
        if r.status == "PENDING":
            if ctx is not None:
                if viewer.id == r.user_id:
                    can_app = admin_bypasses_sod(viewer)
                elif (
                    viewer.id == r.approver_id
                    or (r.approver_id in ctx["delegated_principals"])
                    or (r.escalated_to_id and viewer.id == r.escalated_to_id)
                    or ("APPROVER" in viewer.role_set)
                    or is_admin(viewer)
                ):
                    can_app = True
                else:
                    can_app = False
            else:
                can_app = await reqsvc.approver_capacity(db, viewer, r) is not None
        else:
            can_app = False
        manageable = reqsvc.can_manage(viewer, r)
        d["can_approve"] = can_app
        d["can_cancel"] = bool(r.status == "PENDING" and manageable and not has_lines)
        d["can_edit"] = bool(manageable and r.status != "APPROVED" and not has_lines)
        d["can_delete"] = bool(is_admin(viewer) or (manageable and r.status != "APPROVED" and not has_lines))
        d["can_claim_issue"] = bool(
            r.status == "APPROVED"
            and not issue_done_val
            and has_perm(viewer, "issue:claim")
            and (not r.issue_claimed_by or (r.issue_claimed_by != viewer.id and is_admin(viewer)))
        )
        d["can_release_issue"] = bool(
            r.status == "APPROVED"
            and r.issue_claimed_by
            and not issue_done_val
            and has_perm(viewer, "issue:claim")
            and (r.issue_claimed_by == viewer.id or is_admin(viewer))
        )
        d["can_bind_issue"] = bool(
            r.status == "APPROVED"
            and not issue_done_val
            and has_perm(viewer, "issue:bind")
            and r.issue_claimed_by == viewer.id
        )
        d["can_return_req"] = bool(
            r.status == "APPROVED"
            and not has_lines
            and has_perm(viewer, "issue:return_req")
            and (not r.issue_claimed_by or r.issue_claimed_by == viewer.id or is_admin(viewer))
        )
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


async def reqs_out(db: AsyncSession, reqs: list[Requisition], viewer: User | None = None) -> list[dict]:
    """批量预加载关联实体的申请列表序列化，消除每单 ~17 次 N+1 查询。"""
    if not reqs:
        return []
    req_ids = [r.id for r in reqs]
    proj_ids = {r.project_id for r in reqs}
    uid_set = {
        uid
        for r in reqs
        for uid in (r.user_id, r.created_by, r.approver_id, r.escalated_to_id, r.decided_by, r.issue_claimed_by, r.returned_by)
        if uid
    }
    item_ids = [it.id for r in reqs for it in r.items]
    mat_ids = {it.material_id for r in reqs for it in r.items}

    reqs_with_lines = set(
        (await db.scalars(select(LedgerLine.requisition_id).where(LedgerLine.requisition_id.in_(req_ids)).distinct())).all()
    )
    lines_by_item: dict[int, list[LedgerLine]] = defaultdict(list)
    all_lines: list[LedgerLine] = []
    if item_ids:
        all_lines = list(
            (
                await db.scalars(
                    select(LedgerLine)
                    .options(noload(LedgerLine.events))
                    .where(LedgerLine.req_item_id.in_(item_ids), LedgerLine.level == 1)
                    .order_by(LedgerLine.id)
                )
            ).all()
        )
        for l in all_lines:
            if l.req_item_id is not None:
                lines_by_item[l.req_item_id].append(l)
    erp_line_ids = {l.erp_line_id for l in all_lines if l.erp_line_id}
    erp_lines = (
        {ln.id: ln for ln in (await db.scalars(select(ErpLine).where(ErpLine.id.in_(erp_line_ids)))).all()}
        if erp_line_ids else {}
    )
    erp_doc_ids = {ln.doc_id for ln in erp_lines.values()}
    erp_docs = (
        {
            d.id: d
            for d in (
                await db.scalars(select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.id.in_(erp_doc_ids)))
            ).all()
        }
        if erp_doc_ids else {}
    )
    cand_unbind_line_ids = [l.id for l in all_lines if not l.signed and not l.voided]
    lines_with_events = (
        set((await db.scalars(select(Event.line_id).where(Event.line_id.in_(cand_unbind_line_ids)).distinct())).all())
        if cand_unbind_line_ids and viewer is not None and has_perm(viewer, "issue:unbind")
        else set()
    )
    delegated_principals: set[int] = set()
    if viewer is not None and any(r.status == "PENDING" for r in reqs):
        now = clock.now()
        delegated_principals = set(
            (
                await db.scalars(
                    select(Delegate.principal_id).where(
                        Delegate.agent_id == viewer.id, Delegate.start_at <= now, Delegate.end_at >= now
                    )
                )
            ).all()
        )
    ctx = {
        "users": dict((await db.execute(select(User.id, User.name).where(User.id.in_(uid_set)))).all()) if uid_set else {},
        "projs": {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(proj_ids)))).all()} if proj_ids else {},
        "mats": {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(mat_ids)))).all()} if mat_ids else {},
        "reqs_with_lines": reqs_with_lines,
        "lines_by_item": lines_by_item,
        "erp_lines": erp_lines,
        "erp_docs": erp_docs,
        "lines_with_events": lines_with_events,
        "delegated_principals": delegated_principals,
    }
    return [await req_out(db, r, viewer=viewer, ctx=ctx) for r in reqs]

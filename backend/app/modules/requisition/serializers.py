"""领料申请输出序列化。"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.serial import s
from ...db.models import Event, LedgerLine, Material, Project, Requisition, User
from ...platform.policies import has_perm
from .services import requisition as reqsvc


def req_out(db: Session, r: Requisition, viewer: User | None = None, detail: bool = False) -> dict:
    users = lambda i: db.get(User, i).name if i else None
    p = db.get(Project, r.project_id)
    has_lines = reqsvc.has_lines(db, r)
    can_unbind_perm = viewer is not None and has_perm(viewer, "issue:unbind")
    d = {
        "id": r.id, "no": r.no, "user_id": r.user_id, "user": users(r.user_id), "created_by_id": r.created_by,
        "created_by": users(r.created_by), "project_id": r.project_id,
        "project": p.code, "project_name": p.name, "customer_code": r.customer_code, "reason_code": r.reason_code,
        "remark": r.remark, "expected_return": s(r.expected_return), "long_cycle": r.long_cycle,
        "long_cycle_months": r.long_cycle_months,
        "status": r.status, "has_lines": has_lines, "approver": users(r.approver_id),
        "escalated_to": users(r.escalated_to_id),
        "escalation": r.escalation, "decided_by": users(r.decided_by), "decided_as": r.decided_as,
        "decided_at": s(r.decided_at), "decision_note": r.decision_note,
        "issue_claimed_by_id": r.issue_claimed_by, "issue_claimed_by": users(r.issue_claimed_by),
        "issue_claimed_at": s(r.issue_claimed_at),
        "returned_by": users(r.returned_by), "returned_at": s(r.returned_at), "return_note": r.return_note,
        "created_at": s(r.created_at),
    }
    d["items"] = []
    for it in r.items:
        m = db.get(Material, it.material_id)
        lines = list(db.scalars(select(LedgerLine).where(LedgerLine.req_item_id == it.id, LedgerLine.level == 1)))
        d["items"].append({
            "id": it.id, "material_id": m.id, "material_code": m.code, "material": m.name,
            "spec": m.spec, "unit": m.unit, "qty": s(it.qty), "unit_price": s(m.unit_price),
            "lines": [{
                "id": l.id,
                "code": l.code,
                "signed": l.signed,
                "can_unbind": bool(
                    can_unbind_perm and l.level == 1 and not l.signed and not l.voided
                    and db.scalar(select(Event.id).where(Event.line_id == l.id).limit(1)) is None
                ),
            } for l in lines],
        })
    if viewer is not None:
        d["can_approve"] = r.status == "PENDING" and reqsvc.approver_capacity(db, viewer, r) is not None
        d["can_cancel"] = reqsvc.can_cancel(db, viewer, r)
        d["can_edit"] = reqsvc.can_edit(db, viewer, r)
        d["can_delete"] = reqsvc.can_delete(db, viewer, r)
        d["can_claim_issue"] = reqsvc.can_claim_issue(db, viewer, r)
        d["can_release_issue"] = reqsvc.can_release_issue(db, viewer, r)
        d["can_return_req"] = reqsvc.can_return_req(db, viewer, r)
    if detail:
        d["logs"] = [{
            "id": lg.get("id", idx),
            "action": lg["action"],
            "action_name": reqsvc.REQ_LOG_ACTIONS.get(lg["action"], lg["action"]),
            "operator": users(lg.get("operator_id")) or "系统",
            "note": lg.get("note"),
            "snapshot": lg.get("snapshot"),
            "created_at": lg.get("created_at"),
        } for idx, lg in enumerate(r.logs or [], start=1)]
    return d

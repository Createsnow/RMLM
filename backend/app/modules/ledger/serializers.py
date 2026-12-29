"""领用台账行输出序列化。"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ...api.serial import s
from ...core import clock
from ...core.config import settings
from ...core.errors import BizError
from ...db.models import ErpDoc, ErpLine, LedgerLine, Location, Material, MaterialCode, Project, Requisition, User
from ...platform.common import D
from ...platform.k3cloud import DOC_STATUS_NAMES
from ...platform.policies import has_perm, is_admin, proxy_check
from ...platform.queries import downstream_docs_by_ll_lines
from .services import ledger, lineops


def _can_operate_holder(db: AsyncSession, viewer: User, holder: User) -> bool:
    try:
        proxy_check(db, viewer, holder)
        return True
    except BizError:
        return False


async def line_out(
    db: AsyncSession,
    line: LedgerLine,
    viewer: User,
    c=None,
    full: bool = False,
    *,
    ctx: dict | None = None,
) -> dict:
    c = c or await ledger.load_one(db, line)
    st = ledger.status_of(line, c)
    if ctx is not None:
        m = ctx["mats"][line.material_id]
        p = ctx["projs"][line.project_id]
        req = ctx["reqs"].get(line.requisition_id)
        holder = ctx["users"][line.holder_id]
        loc = ctx["locs"].get(line.location_id) if line.location_id else None
        user_obj = ctx["users"][line.user_id]
        wms_bound = line.code in ctx["wms_codes"]
    else:
        m = await db.get(Material, line.material_id)
        p = await db.get(Project, line.project_id)
        req = await db.get(Requisition, line.requisition_id)
        holder = await db.get(User, line.holder_id)
        loc = await db.get(Location, line.location_id) if line.location_id else None
        user_obj = await db.get(User, line.user_id)
        wms_bound = await db.scalar(
            select(MaterialCode.id).where(MaterialCode.code == line.code, MaterialCode.source == "WMS")
        ) is not None
    price = D(line.unit_price or 0)
    flags = []
    if line.long_cycle:
        flags.append("长周期" + ("（已按标准类）" if line.long_cycle_lapsed else ""))
    if holder.frozen:
        flags.append("冻结")
    if c.proxy_events:
        flags.append("代录")
    if line.self_issue:
        flags.append("自领自开")
    if st not in ("S6", "S7") and (c.scrap_pending > 0 or c.return_pending > 0):
        flags.append("待开单")
    if line.locked:
        flags.append("锁定")
    if any(e.etype == "TRANSFER_REQ" and e.status == "PENDING" and not e.to_user_id for e in c.events):
        flags.append("外部·待认领")
    out = None
    if line.location_text and st == "S3":
        out = await lineops.out_dest(db, line, c.events)
        if out:
            flags.append("外出·" + {"D08": "委外加工", "D09": "展会 / 出差"}.get(out, out))
    pending_transfer = next((e for e in c.events if e.etype == "TRANSFER_REQ" and e.status == "PENDING"), None)
    if pending_transfer and pending_transfer.to_user_id:
        pt_u = ctx["users"].get(pending_transfer.to_user_id) if ctx is not None else await db.get(User, pending_transfer.to_user_id)
        pt_to_user = pt_u.name if pt_u else None
    else:
        pt_to_user = None
    pending_transfer_out = (
        {
            "id": pending_transfer.id,
            "to_user": pt_to_user,
            "to_user_id": pending_transfer.to_user_id,
            "external": (pending_transfer.extra or {}).get("external"),
            "reason": pending_transfer.reason,
            "operator_id": pending_transfer.operator_id,
        }
        if pending_transfer
        else None
    )
    pending_req_ev = next((e for e in c.events if e.etype in ("RENEW", "DUE_CHANGE") and e.status == "PENDING"), None)
    pending_request_out = (
        {
            "id": pending_req_ev.id,
            "etype": pending_req_ev.etype,
            "etype_name": lineops.etype_name(pending_req_ev.etype),
            "reason": pending_req_ev.reason,
            "extra": pending_req_ev.extra,
            "created_at": s(pending_req_ev.created_at),
        }
        if pending_req_ev
        else None
    )
    lab_pending_ids = lineops.pending_lab_ids(c.events)
    can = _can_operate_holder(db, viewer, holder) and not line.locked and not line.voided
    active = line.signed and c.balance > 0
    actions_out = {
        "sign": (not line.signed) and (viewer.id == line.holder_id or is_admin(viewer)) and not line.locked and not line.voided,
        "sign_needs_codes": (not line.signed) and settings.wms_enabled,
        "consume": can and active, "split": can and active, "return": can and active, "scrap": can and active,
        "hold": can and active and st not in ("S3", "S5"), "move": can and st == "S3",
        "go_out": can and active and st != "S5",
        "transfer": can and active and pending_transfer is None,
        "confirm_transfer": bool(pending_transfer and pending_transfer.to_user_id
                                 and (pending_transfer.to_user_id == viewer.id or is_admin(viewer))),
        "cancel_transfer": bool(pending_transfer and (viewer.id in (pending_transfer.operator_id, line.holder_id)
                                                      or is_admin(viewer))),
        "assign_transfer": bool(pending_transfer and not pending_transfer.to_user_id and has_perm(viewer, "transfer:assign")),
        "conclusion": can or viewer.id == line.holder_id,
        "qconfirm": can and active and line.long_cycle,
        "renew": can and active and line.long_cycle,
        "due_change": can and active,
        "reversal": has_perm(viewer, "reversal:request", "recon:close"),
        "unbind": bool(line.level == 1 and not line.signed and not line.voided and not c.events and has_perm(viewer, "issue:unbind")),
        "unlock": bool(line.locked and not line.voided and is_admin(viewer)),
        "delete": is_admin(viewer),
    }
    if viewer.clearance_only:
        allowed = {"sign", "sign_needs_codes", "return", "transfer", "cancel_transfer"}
        actions_out = {key: value and key in allowed and line.holder_id == viewer.id for key, value in actions_out.items()}
    today = clock.today()
    d = {
        "id": line.id, "code": line.code, "level": line.level, "parent_id": line.parent_id, "root_id": line.root_id,
        "requisition_id": line.requisition_id, "requisition_no": req.no if req else None,
        "material_id": m.id, "material_code": m.code, "material": m.name, "spec": m.spec, "unit": m.unit,
        "project_id": p.id, "project": p.code, "project_name": p.name, "customer_code": req.customer_code if req else None,
        "reason_code": req.reason_code if req else None,
        "qty": s(D(line.qty)), "unit_price": s(line.unit_price), "user": user_obj.name,
        "user_id": line.user_id, "holder": holder.name, "holder_id": holder.id,
        "location": loc.name if loc else line.location_text, "location_id": line.location_id,
        "location_text": line.location_text, "out_dest": out, "due_date": s(line.due_date),
        "days_to_due": (line.due_date - today).days if line.due_date else None,
        "long_cycle": bool(line.long_cycle), "long_cycle_lapsed": bool(line.long_cycle_lapsed),
        "long_cycle_max": s(line.long_cycle_max), "signed": line.signed, "status": st,
        "status_name": ledger.STATUS_NAMES[st], "flags": flags, "overdue": st == "S5", "locked": line.locked,
        "lock_reason": line.lock_reason,
        "consumed": s(c.consumed), "loss": s(c.loss), "split_out": s(c.split_out), "returned": s(c.returned),
        "scrapped": s(c.scrapped), "balance": s(c.balance),
        "balance_amount": str((max(c.balance, D(0)) * price).quantize(Decimal("0.01"))),
        "return_pending": s(c.return_pending), "scrap_pending": s(c.scrap_pending),
        "last_action_at": s(c.last_action_at), "created_at": s(line.created_at),
        "voided": line.voided, "wms_bound": wms_bound,
        "code_kind": "WMS" if wms_bound else ("LINE" if line.code.startswith("LN") else "RM"),
        "pending_transfer": pending_transfer_out,
        "pending_request": pending_request_out,
        "lab_pending": lab_pending_ids,
        "lab_pending_count": len(lab_pending_ids),
        "actions": actions_out,
    }
    root_erp_line: ErpLine | None = None
    root_erp_doc: ErpDoc | None = None
    if line.erp_line_id or line.root_id:
        root_id = line.root_id or line.id
        root = ctx["roots"].get(root_id) if ctx is not None else await db.get(LedgerLine, root_id)
        if root and root.erp_line_id:
            ln = ctx["erp_lines"].get(root.erp_line_id) if ctx is not None else await db.get(ErpLine, root.erp_line_id)
            doc = (ctx["erp_docs"].get(ln.doc_id) if ctx is not None else await db.get(ErpDoc, ln.doc_id)) if ln else None
            if doc:
                root_erp_line, root_erp_doc = ln, doc
                d["erp_doc_no"], d["erp_line_no"] = doc.no, ln.line_no
                d["erp_approved"] = doc.erp_approved
                d["erp_doc_status"] = doc.erp_doc_status
                d["erp_cancel_status"] = doc.erp_cancel_status
                if mismatch := lineops.sign_mismatch(line, ln):
                    d["sign_mismatch"] = mismatch
                    actions_out["sign"] = False
    if not full:
        return d
    down_items = []
    if root_erp_line is not None and root_erp_doc is not None:
        down_map = await downstream_docs_by_ll_lines(db, [root_erp_line], {root_erp_doc.id: root_erp_doc})
        for it in down_map.get(root_erp_line.id, []):
            st_code = it.get("erp_doc_status")
            down_items.append({
                **it,
                "erp_doc_status_name": DOC_STATUS_NAMES.get(st_code, st_code) if st_code else None,
            })
    d["erp_downstream_docs"] = down_items
    unalloc_sum = sum((D(it["unallocated_qty"]) for it in down_items if it.get("erp_approved")), D(0))
    d["erp_downstream_unallocated"] = s(unalloc_sum)
    d["requisition"] = (
        {"id": req.id, "no": req.no, "reason_code": req.reason_code, "remark": req.remark, "status": req.status}
        if req else None
    )
    users: dict[int, str] = {}

    async def uname(i):
        if i and i not in users:
            users[i] = (await db.get(User, i)).name
        return users.get(i)

    reversed_ids = {e.reverses_id for e in c.events if e.etype == "REVERSAL" and e.status == "EFFECTIVE"}
    ev_rows = []
    for e in c.events:
        ev_loc = (await db.get(Location, e.location_id)).name if e.location_id else (e.extra or {}).get("place")
        ev_rows.append({
            "id": e.id, "etype": e.etype, "etype_name": lineops.etype_name(e.etype), "qty": s(e.qty), "dest": e.dest,
            "is_loss": e.is_loss, "loss_reason": e.loss_reason, "scrap_mode": e.scrap_mode, "scrap_reason": e.scrap_reason,
            "box": e.box, "to_user": await uname(e.to_user_id), "to_user_id": e.to_user_id, "reason": e.reason, "note": e.note,
            "operator": await uname(e.operator_id), "holder": await uname(e.holder_id), "is_proxy": e.is_proxy,
            "photos": e.photos or [], "status": e.status, "reverses_id": e.reverses_id, "reversed": e.id in reversed_ids,
            "extra": e.extra, "code": e.code, "created_at": s(e.created_at),
            "location": ev_loc,
        })
    d["events"] = ev_rows
    codes = list((await db.scalars(select(MaterialCode).where(MaterialCode.line_id == line.id).order_by(MaterialCode.id))).all())
    d["codes"] = [
        {
            "code": k.code, "layer": k.layer, "parent_code": k.parent_code, "qty_init": s(k.qty_init),
            "state": ledger.code_state(k, line, c), "replaced_at": s(k.replaced_at), "source": k.source,
        }
        for k in codes
    ]
    d["children"] = [
        {"id": k.id, "code": k.code, "qty": s(k.qty), "voided": k.voided}
        for k in (await db.scalars(select(LedgerLine).where(LedgerLine.parent_id == line.id))).all()
    ]
    return d


async def lines_out(db: AsyncSession, lines: list[LedgerLine], viewer: User, calcs: dict) -> list[dict]:
    """批量预加载关联实体的台账列表序列化，将 N×11 次查询降至常数级查询。"""
    if not lines:
        return []
    mat_ids = {l.material_id for l in lines}
    proj_ids = {l.project_id for l in lines}
    req_ids = {l.requisition_id for l in lines if l.requisition_id}
    loc_ids = {l.location_id for l in lines if l.location_id}
    uid_set = {uid for l in lines for uid in (l.holder_id, l.user_id) if uid}
    for l in lines:
        c = calcs[l.id]
        for e in c.events:
            if e.etype == "TRANSFER_REQ" and e.status == "PENDING" and e.to_user_id:
                uid_set.add(e.to_user_id)
    codes = [l.code for l in lines]
    roots: dict[int, LedgerLine] = {l.id: l for l in lines}
    missing_roots = {(l.root_id or l.id) for l in lines if (l.erp_line_id or l.root_id)} - set(roots)
    if missing_roots:
        for r in (
            await db.scalars(select(LedgerLine).options(noload(LedgerLine.events)).where(LedgerLine.id.in_(missing_roots)))
        ).all():
            roots[r.id] = r
    erp_line_ids = {
        roots[l.root_id or l.id].erp_line_id
        for l in lines
        if (l.erp_line_id or l.root_id) and (l.root_id or l.id) in roots and roots[l.root_id or l.id].erp_line_id
    }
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
    ctx = {
        "mats": {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(mat_ids)))).all()} if mat_ids else {},
        "projs": {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(proj_ids)))).all()} if proj_ids else {},
        "reqs": (
            {
                r.id: r
                for r in (
                    await db.scalars(select(Requisition).options(noload(Requisition.items)).where(Requisition.id.in_(req_ids)))
                ).all()
            }
            if req_ids else {}
        ),
        "users": {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(uid_set)))).all()} if uid_set else {},
        "locs": {x.id: x for x in (await db.scalars(select(Location).where(Location.id.in_(loc_ids)))).all()} if loc_ids else {},
        "wms_codes": set(
            (await db.scalars(select(MaterialCode.code).where(MaterialCode.code.in_(codes), MaterialCode.source == "WMS"))).all()
        ) if codes else set(),
        "roots": roots,
        "erp_lines": erp_lines,
        "erp_docs": erp_docs,
    }
    return [await line_out(db, l, viewer, calcs[l.id], ctx=ctx) for l in lines]

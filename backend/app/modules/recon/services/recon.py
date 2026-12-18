"""单据级对账与逐单/月度关账引擎。

核心口径（业务与财务对齐版）：
1. 以每张在管其他出库单（LL / AB，排除未绑定历史补拉单）为主锚点构建单据对账组；
   未关联任何出库单的在管退库单（其他入库单 TL）以孤立退库单兜底纳入，确保零遗漏；
2. 领料对账员（KEEPER）只看本人经手的单据（接单/绑定人、退库核销人或已认领归属本人），
   无人工经手人（如系统按备注自动绑定或尚未绑定）的进入公共待认领池供认领；
   核对两大核心：① 单对单（其他入库单源单号是否对得上绑定的其他出库单）；
   ② 单下物料编码对物料编码、数量对数量（三方对照：出库量 / 中台已耗用 / 退库入库量 / 结存）；
   核对后点击「确认对账」流转给关账复核员；
3. 关账复核员（FINANCE）查看全部单据对账信息（含完整时间链、单对单、物料编码与数量对照），
   自主决定逐单「关账」（不因合理差异硬拦截）或「退回重对」，并在当月单据均逐单关账且无待审冲销后执行月末总关账。
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import delete as sql_delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....api.serial import s
from ....core import clock
from ....core.errors import BizError, forbid
from ....db.models import (
    DocAlloc,
    DocRecon,
    ErpDoc,
    ErpLine,
    Event,
    LedgerLine,
    Material,
    Project,
    Requisition,
    Todo,
    User,
)
from ....platform.common import D, add_todo, add_todos_bulk, close_todos, notify, period_of, qs, users_with_role
from ....platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ....platform.policies import has_perm, is_admin, require_perm
from ....platform.queries import doc_source_scopes, list_period_closes, live_alloc_by_erp_line, period_closed, set_period_close

CHECK_STATUS_NAMES: dict[str, str] = {
    "MATCHED": "已对平",
    "IN_USE": "在制使用中",
    "ERP_INVALID": "金蝶未审/已作废",
    "MAT_MISMATCH": "物料编码不符",
    "OVER_RETURN": "退库超量",
    "SRC_MISMATCH": "源单不符",
    "UNBOUND": "出库未绑定",
    "RETURN_NO_DOC": "退库未核销单据",
    "UNALLOCATED": "退库单待核销",
    "QTY_MISMATCH": "数量未平",
}

LINK_STATUS_NAMES: dict[str, str] = {
    "MATCH": "源单一致",
    "SRC_MISMATCH": "源单不符",
    "SRC_MISSING": "退库单缺源单",
    "UNALLOCATED": "有源单待核销",
    "ERP_INVALID": "金蝶未审/作废",
}

STATE_NAMES: dict[str, str] = {
    "PENDING": "待对账",
    "CONFIRMED": "待财务关账",
    "CLOSED": "已关账",
}

# 单据级核对结论严重度排序（靠前者优先上浮为整单核对状态）
_STATUS_PRIORITY = (
    "ERP_INVALID",
    "MAT_MISMATCH",
    "OVER_RETURN",
    "SRC_MISMATCH",
    "UNBOUND",
    "RETURN_NO_DOC",
    "UNALLOCATED",
    "QTY_MISMATCH",
    "IN_USE",
    "MATCHED",
)
_PRIO_RANK = {k: i for i, k in enumerate(_STATUS_PRIORITY)}
_OK_STATUSES = {"MATCHED", "IN_USE"}


def _dt_str(v: datetime | date | None) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.isoformat(sep=" ", timespec="seconds")
    return v.isoformat()


def _min_dt(vals: list[datetime | None]) -> datetime | None:
    clean = [v for v in vals if v is not None]
    return min(clean) if clean else None


def _max_dt(vals: list[datetime | None]) -> datetime | None:
    clean = [v for v in vals if v is not None]
    return max(clean) if clean else None


def _pick_worst(statuses: list[str]) -> str:
    if not statuses:
        return "MATCHED"
    return min(statuses, key=lambda st: _PRIO_RANK.get(st, 99))


async def _compute_all(db: AsyncSession) -> dict[int, dict]:
    """全量计算在管单据（其他出库单为主，孤立退库单兜底）的三方对账详情。

    返回 {erp_doc.id: detail_dict}。
    """
    docs = list(
        (await db.scalars(select(ErpDoc).options(noload(ErpDoc.lines)).order_by(ErpDoc.doc_date.desc(), ErpDoc.id.desc()))).all()
    )
    if not docs:
        return {}
    doc_by_id = {d.id: d for d in docs}
    doc_by_no = {d.no: d for d in docs}

    all_erp_lines = list((await db.scalars(select(ErpLine).order_by(ErpLine.doc_id, ErpLine.line_no, ErpLine.id))).all())
    lines_by_doc: dict[int, list[ErpLine]] = defaultdict(list)
    erp_line_by_id: dict[int, ErpLine] = {}
    for ln in all_erp_lines:
        lines_by_doc[ln.doc_id].append(ln)
        erp_line_by_id[ln.id] = ln

    # 排除已生效冲销的事件及其分摊
    reversed_ids = set(
        (await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL", Event.status == "EFFECTIVE"))).all()
    )
    all_allocs = list((await db.scalars(select(DocAlloc).order_by(DocAlloc.id))).all())
    live_allocs = [a for a in all_allocs if a.event_id not in reversed_ids]

    alloc_by_erp_line: dict[int, Decimal] = defaultdict(lambda: D(0))
    allocs_by_event: dict[int, list[DocAlloc]] = defaultdict(list)
    allocs_by_erp_line: dict[int, list[DocAlloc]] = defaultdict(list)
    for a in live_allocs:
        alloc_by_erp_line[a.erp_line_id] += D(a.qty)
        allocs_by_event[a.event_id].append(a)
        allocs_by_erp_line[a.erp_line_id].append(a)

    scopes = await doc_source_scopes(db, docs, lines_by_doc, alloc_by_erp_line)

    out_docs = [d for d in docs if d.doc_type in ("LL", "AB") and not scopes[d.id]["history_source_only"]]
    tl_docs = [d for d in docs if d.doc_type == "TL" and not scopes[d.id]["history_source_only"]]
    out_doc_ids = {d.id for d in out_docs}

    # 预加载台账、申请、事件、物料、项目、用户（仅按实际引用 ID 加载，避免全表扫 20 万+ 物料）
    all_ledgers = list(
        (
            await db.scalars(
                select(LedgerLine)
                .options(noload(LedgerLine.events))
                .where(LedgerLine.voided.is_(False))
                .order_by(LedgerLine.id)
            )
        ).all()
    )
    roots_by_erp_line: dict[int, list[LedgerLine]] = defaultdict(list)
    ledgers_by_root: dict[int, list[LedgerLine]] = defaultdict(list)
    for ll in all_ledgers:
        rid = ll.root_id or ll.id
        ledgers_by_root[rid].append(ll)
        if ll.level == 1 and ll.erp_line_id:
            roots_by_erp_line[ll.erp_line_id].append(ll)

    all_events = list(
        (
            await db.scalars(
                select(Event)
                .where(Event.status == "EFFECTIVE", Event.etype != "REVERSAL")
                .order_by(Event.id)
            )
        ).all()
    )
    events_by_line: dict[int, list[Event]] = defaultdict(list)
    for ev in all_events:
        if ev.id not in reversed_ids:
            events_by_line[ev.line_id].append(ev)

    needed_req_ids = {ll.requisition_id for ll in all_ledgers if ll.requisition_id}
    reqs_by_id = (
        {
            r.id: r
            for r in (
                await db.scalars(
                    select(Requisition).options(noload(Requisition.items)).where(Requisition.id.in_(needed_req_ids))
                )
            ).all()
        }
        if needed_req_ids else {}
    )
    needed_mat_ids = {ln.material_id for ln in all_erp_lines} | {ll.material_id for ll in all_ledgers}
    mats_by_id = (
        {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(needed_mat_ids)))).all()}
        if needed_mat_ids else {}
    )
    needed_proj_ids = {ll.project_id for ll in all_ledgers}
    projs_by_id = (
        {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(needed_proj_ids)))).all()}
        if needed_proj_ids else {}
    )
    users_by_id = {u.id: u for u in (await db.scalars(select(User))).all()}

    def uname(uid: int | None) -> str | None:
        u = users_by_id.get(uid) if uid else None
        return u.name if u else None

    # 为金蝶源单快速索引：src_bill_no -> [ErpLine(TL)], src_entry_id -> [ErpLine(TL)]
    tl_lines_by_src_no: dict[str, list[ErpLine]] = defaultdict(list)
    tl_lines_by_src_entry: dict[int, list[ErpLine]] = defaultdict(list)
    for td in tl_docs:
        for tln in lines_by_doc.get(td.id, []):
            if D(tln.qty) <= 0:
                continue
            if tln.src_bill_no:
                tl_lines_by_src_no[tln.src_bill_no.strip()].append(tln)
            if tln.src_entry_id:
                tl_lines_by_src_entry[int(tln.src_entry_id)].append(tln)

    linked_tl_doc_ids: set[int] = set()
    computed: dict[int, dict] = {}

    for out_doc in out_docs:
        out_lines = [ln for ln in lines_by_doc.get(out_doc.id, []) if D(ln.qty) > 0]
        out_entry_ids = {int(ln.erp_entry_id) for ln in out_lines if ln.erp_entry_id}

        # 收集绑定的一级领用行与完整子行家族
        bound_roots: list[LedgerLine] = []
        bound_roots_by_mat: dict[int, list[LedgerLine]] = defaultdict(list)
        for ln in out_lines:
            for root in roots_by_erp_line.get(ln.id, []):
                bound_roots.append(root)
                bound_roots_by_mat[root.material_id].append(root)

        family_lines: list[LedgerLine] = []
        seen_ll: set[int] = set()
        for root in bound_roots:
            for ll in ledgers_by_root.get(root.id, [root]):
                if ll.id not in seen_ll:
                    seen_ll.add(ll.id)
                    family_lines.append(ll)

        family_by_mat: dict[int, list[LedgerLine]] = defaultdict(list)
        for ll in family_lines:
            family_by_mat[ll.material_id].append(ll)

        # 申请、项目、领用人、经手人收集
        req_ids = sorted({r.requisition_id for r in bound_roots if r.requisition_id})
        reqs = [reqs_by_id[rid] for rid in req_ids if rid in reqs_by_id]
        proj_codes = sorted({projs_by_id[r.project_id].code for r in bound_roots if r.project_id in projs_by_id})
        if not proj_codes:
            proj_codes = sorted({ln.project_code for ln in out_lines if ln.project_code})
        applicants = sorted({uname(r.user_id) for r in bound_roots if uname(r.user_id)})
        holders = sorted({uname(ll.holder_id) for ll in family_lines if uname(ll.holder_id)})

        handler_ids: set[int] = set()
        for root in bound_roots:
            if root.issued_by:
                handler_ids.add(root.issued_by)
        for r in reqs:
            if r.issue_claimed_by:
                handler_ids.add(r.issue_claimed_by)
        if out_doc.source == "MANUAL" and out_doc.created_by:
            handler_ids.add(out_doc.created_by)

        # 收集通过中台核销（DocAlloc）关联到本出库单的退库单行
        alloc_for_out_by_tl_line: dict[int, Decimal] = defaultdict(lambda: D(0))
        alloc_times_by_tl_doc: dict[int, list[datetime]] = defaultdict(list)
        alloc_users_by_tl_doc: dict[int, set[int]] = defaultdict(set)
        return_events: list[Event] = []
        for ll in family_lines:
            for ev in events_by_line.get(ll.id, []):
                if ev.etype == "RETURN" or (ev.etype == "SCRAP" and ev.scrap_mode == "WHOLE"):
                    return_events.append(ev)
                    for a in allocs_by_event.get(ev.id, []):
                        tln = erp_line_by_id.get(a.erp_line_id)
                        if not tln:
                            continue
                        tdoc = doc_by_id.get(tln.doc_id)
                        if not tdoc or tdoc.doc_type != "TL":
                            continue
                        alloc_for_out_by_tl_line[tln.id] += D(a.qty)
                        if a.created_at:
                            alloc_times_by_tl_doc[tdoc.id].append(a.created_at)
                        if a.created_by:
                            alloc_users_by_tl_doc[tdoc.id].add(a.created_by)
                            handler_ids.add(a.created_by)

        # 收集通过金蝶源单号 / 源分录内码指向本出库单的退库单行
        src_tl_lines_by_id: dict[int, ErpLine] = {}
        for tln in tl_lines_by_src_no.get(out_doc.no, []):
            src_tl_lines_by_id[tln.id] = tln
        for eid in out_entry_ids:
            for tln in tl_lines_by_src_entry.get(eid, []):
                src_tl_lines_by_id[tln.id] = tln

        # 并集：与本出库单有关的所有退库单行
        relevant_tl_line_ids = set(alloc_for_out_by_tl_line.keys()) | set(src_tl_lines_by_id.keys())
        tl_lines_by_tdoc: dict[int, list[ErpLine]] = defaultdict(list)
        for tlid in sorted(relevant_tl_line_ids):
            tln = erp_line_by_id.get(tlid)
            if tln and tln.doc_id in doc_by_id:
                tl_lines_by_tdoc[tln.doc_id].append(tln)
                linked_tl_doc_ids.add(tln.doc_id)

        # ---- 单对单（其他入库单 vs 绑定其他出库单）校验 ----
        in_docs_out: list[dict] = []
        doc_src_ok = True
        link_issue_count = 0
        for tdid, tlines in sorted(tl_lines_by_tdoc.items(), key=lambda kv: (doc_by_id[kv[0]].doc_date, kv[0])):
            tdoc = doc_by_id[tdid]
            tlines.sort(key=lambda x: (x.line_no, x.id))
            if tdoc.received_by:
                handler_ids.add(tdoc.received_by)
            src_nos = sorted({(ln.src_bill_no or "").strip() for ln in tlines if (ln.src_bill_no or "").strip()})
            alloc_sum = sum((alloc_for_out_by_tl_line.get(ln.id, D(0)) for ln in tlines), D(0))
            # 对本出库单归属的退库单数量：源单指向本单的按原单行量，跨单核销的按分摊到本单的量
            doc_qty_for_out = D(0)
            unalloc_for_out = D(0)
            has_src_mismatch = False
            has_src_missing = False
            has_unalloc = False
            for ln in tlines:
                is_src_hit = (ln.src_bill_no or "").strip() == out_doc.no or (
                    bool(ln.src_entry_id) and int(ln.src_entry_id) in out_entry_ids
                )
                al = alloc_for_out_by_tl_line.get(ln.id, D(0))
                if is_src_hit:
                    doc_qty_for_out += D(ln.qty)
                    line_total_alloc = alloc_by_erp_line.get(ln.id, D(0))
                    rem = max(D(0), D(ln.qty) - line_total_alloc)
                    unalloc_for_out += rem
                    if rem > 0 or al == 0:
                        has_unalloc = True
                else:
                    doc_qty_for_out += al
                    if (ln.src_bill_no or "").strip():
                        has_src_mismatch = True
                    else:
                        has_src_missing = True

            if not tdoc.erp_approved:
                lstatus = "ERP_INVALID"
                doc_src_ok = False
                link_issue_count += 1
            elif has_src_mismatch:
                lstatus = "SRC_MISMATCH"
                doc_src_ok = False
                link_issue_count += 1
            elif has_src_missing:
                lstatus = "SRC_MISSING"
                doc_src_ok = False
                link_issue_count += 1
            elif has_unalloc or alloc_sum <= 0:
                lstatus = "UNALLOCATED"
                link_issue_count += 1
            else:
                lstatus = "MATCH"

            in_docs_out.append({
                "doc_id": tdoc.id,
                "doc_no": tdoc.no,
                "doc_date": s(tdoc.doc_date),
                "erp_bill_type": tdoc.erp_bill_type,
                "erp_doc_status": tdoc.erp_doc_status,
                "erp_doc_status_name": DOC_STATUS_NAMES.get(tdoc.erp_doc_status, tdoc.erp_doc_status) if tdoc.erp_doc_status else None,
                "erp_cancel_status": tdoc.erp_cancel_status,
                "erp_cancel_status_name": CANCEL_STATUS_NAMES.get(tdoc.erp_cancel_status, tdoc.erp_cancel_status) if tdoc.erp_cancel_status else None,
                "erp_approved": tdoc.erp_approved,
                "src_bill_nos": src_nos,
                "src_matched": lstatus == "MATCH",
                "link_status": lstatus,
                "link_status_name": LINK_STATUS_NAMES.get(lstatus, lstatus),
                "qty": qs(doc_qty_for_out),
                "allocated_qty": qs(alloc_sum),
                "unallocated_qty": qs(unalloc_for_out),
                "received": tdoc.received,
                "received_at": _dt_str(tdoc.received_at),
                "allocated_at": _dt_str(_max_dt(alloc_times_by_tl_doc.get(tdoc.id, []))),
                "allocated_by": "、".join(sorted({uname(uid) for uid in alloc_users_by_tl_doc.get(tdoc.id, set()) if uname(uid)})) or None,
            })

        # ---- 单下物料编码对物料编码、数量对数量（三方对照） ----
        out_lines_by_mat: dict[int, list[ErpLine]] = defaultdict(list)
        mat_order: list[int] = []
        for ln in out_lines:
            out_lines_by_mat[ln.material_id].append(ln)
            if ln.material_id not in mat_order:
                mat_order.append(ln.material_id)

        tl_lines_by_mat: dict[int, list[ErpLine]] = defaultdict(list)
        for tlid in sorted(relevant_tl_line_ids):
            tln = erp_line_by_id.get(tlid)
            if not tln:
                continue
            tl_lines_by_mat[tln.material_id].append(tln)
            if tln.material_id not in mat_order:
                mat_order.append(tln.material_id)

        mat_rows: list[dict] = []
        mat_statuses: list[str] = []
        doc_mat_ok = True
        doc_qty_ok = True
        issue_count = 0
        total_out_qty = D(0)
        total_consumed_qty = D(0)
        total_reg_return_qty = D(0)
        total_in_qty = D(0)
        total_balance_qty = D(0)

        for mid in mat_order:
            m = mats_by_id.get(mid)
            o_lns = out_lines_by_mat.get(mid, [])
            t_lns = tl_lines_by_mat.get(mid, [])
            in_out = bool(o_lns)
            out_q = sum((D(ln.qty) for ln in o_lns), D(0))
            bound_roots_m = bound_roots_by_mat.get(mid, [])
            bound_q = sum((D(r.qty) for r in bound_roots_m), D(0))

            consumed_q = D(0)
            loss_q = D(0)
            reg_good_q = D(0)
            reg_scrap_q = D(0)
            for ll in family_by_mat.get(mid, []):
                for ev in events_by_line.get(ll.id, []):
                    eq = D(ev.qty)
                    if ev.etype == "CONSUME":
                        consumed_q += eq
                        if ev.is_loss:
                            loss_q += eq
                    elif ev.etype == "RETURN":
                        reg_good_q += eq
                    elif ev.etype == "SCRAP" and ev.scrap_mode == "WHOLE":
                        reg_scrap_q += eq
            reg_ret_q = reg_good_q + reg_scrap_q
            balance_q = bound_q - consumed_q - reg_ret_q

            in_doc_q = D(0)
            alloc_q = D(0)
            mat_src_ok = True
            mat_erp_ok = out_doc.erp_approved
            in_refs: list[dict] = []
            for tln in t_lns:
                tdoc = doc_by_id[tln.doc_id]
                if not tdoc.erp_approved:
                    mat_erp_ok = False
                al = alloc_for_out_by_tl_line.get(tln.id, D(0))
                is_src_hit = (tln.src_bill_no or "").strip() == out_doc.no or (
                    bool(tln.src_entry_id) and int(tln.src_entry_id) in out_entry_ids
                )
                if not is_src_hit:
                    mat_src_ok = False
                eff_in_q = D(tln.qty) if is_src_hit else al
                in_doc_q += eff_in_q
                alloc_q += al
                in_refs.append({
                    "doc_id": tdoc.id,
                    "doc_no": tdoc.no,
                    "line_no": tln.line_no,
                    "doc_date": s(tdoc.doc_date),
                    "qty": qs(eff_in_q),
                    "doc_line_qty": qs(D(tln.qty)),
                    "allocated_qty": qs(al),
                    "src_bill_no": tln.src_bill_no,
                    "src_matched": is_src_hit,
                    "erp_approved": tdoc.erp_approved,
                })

            over_ret = in_doc_q > out_q
            mat_ok = in_out
            qty_ok = (
                mat_erp_ok
                and mat_ok
                and not over_ret
                and bound_q == out_q
                and reg_ret_q == alloc_q
                and in_doc_q == alloc_q
            )

            if not mat_erp_ok:
                istatus = "ERP_INVALID"
            elif not mat_ok:
                istatus = "MAT_MISMATCH"
            elif over_ret:
                istatus = "OVER_RETURN"
            elif not mat_src_ok:
                istatus = "SRC_MISMATCH"
            elif bound_q == 0 and out_q > 0:
                istatus = "UNBOUND"
            elif reg_ret_q > alloc_q:
                istatus = "RETURN_NO_DOC"
            elif in_doc_q > alloc_q:
                istatus = "UNALLOCATED"
            elif bound_q != out_q or reg_ret_q != alloc_q:
                istatus = "QTY_MISMATCH"
            elif balance_q > 0:
                istatus = "IN_USE"
            else:
                istatus = "MATCHED"

            if not mat_ok:
                doc_mat_ok = False
            if not mat_src_ok:
                doc_src_ok = False
            if not qty_ok:
                doc_qty_ok = False
            if istatus not in _OK_STATUSES:
                issue_count += 1
            mat_statuses.append(istatus)

            total_out_qty += out_q
            total_consumed_qty += consumed_q
            total_reg_return_qty += reg_ret_q
            total_in_qty += in_doc_q
            total_balance_qty += balance_q

            mat_rows.append({
                "material_id": mid,
                "material_code": m.code if m else "",
                "material_name": m.name if m else "",
                "spec": m.spec if m else None,
                "unit": m.unit if m else "",
                "out_line_nos": [ln.line_no for ln in o_lns],
                "in_out_doc": in_out,
                "out_qty": qs(out_q),
                "bound_qty": qs(bound_q),
                "consumed_qty": qs(consumed_q),
                "loss_qty": qs(loss_q),
                "reg_good_return_qty": qs(reg_good_q),
                "reg_scrap_return_qty": qs(reg_scrap_q),
                "reg_return_qty": qs(reg_ret_q),
                "in_qty": qs(in_doc_q),
                "allocated_qty": qs(alloc_q),
                "out_minus_in": qs(out_q - in_doc_q),
                "balance_qty": qs(balance_q),
                "src_ok": mat_src_ok,
                "mat_ok": mat_ok,
                "qty_ok": qty_ok,
                "status": istatus,
                "status_name": CHECK_STATUS_NAMES.get(istatus, istatus),
                "in_refs": in_refs,
                "ledger_line_ids": [r.id for r in bound_roots_m],
                "ledger_codes": [r.code for r in bound_roots_m],
            })

        if not out_doc.erp_approved:
            doc_status = "ERP_INVALID"
            doc_qty_ok = False
            issue_count = max(issue_count, 1)
        else:
            doc_status = _pick_worst(mat_statuses)
        if not doc_src_ok and doc_status in _OK_STATUSES:
            doc_status = "SRC_MISMATCH"
        issue_count = max(issue_count, link_issue_count)

        all_alloc_times = [dt for dts in alloc_times_by_tl_doc.values() for dt in dts]
        in_doc_dates = sorted({d["doc_date"] for d in in_docs_out if d.get("doc_date")})

        computed[out_doc.id] = {
            "erp_doc_id": out_doc.id,
            "erp_doc_no": out_doc.no,
            "doc_type": out_doc.doc_type,
            "erp_bill_type": out_doc.erp_bill_type,
            "doc_date": s(out_doc.doc_date),
            "period": period_of(out_doc.doc_date),
            "erp_doc_status": out_doc.erp_doc_status,
            "erp_doc_status_name": DOC_STATUS_NAMES.get(out_doc.erp_doc_status, out_doc.erp_doc_status) if out_doc.erp_doc_status else None,
            "erp_cancel_status": out_doc.erp_cancel_status,
            "erp_approved": out_doc.erp_approved,
            "remark": out_doc.remark,
            "req_nos": [r.no for r in reqs],
            "req_ids": [r.id for r in reqs],
            "projects": proj_codes,
            "applicants": applicants,
            "holders": holders,
            "handler_ids": sorted(handler_ids),
            "handlers": [uname(uid) for uid in sorted(handler_ids) if uname(uid)],
            "in_docs": in_docs_out,
            "in_doc_count": len(in_docs_out),
            "materials": mat_rows,
            "material_count": len(mat_rows),
            "totals": {
                "out_qty": qs(total_out_qty),
                "consumed_qty": qs(total_consumed_qty),
                "reg_return_qty": qs(total_reg_return_qty),
                "in_qty": qs(total_in_qty),
                "out_minus_in": qs(total_out_qty - total_in_qty),
                "balance_qty": qs(total_balance_qty),
            },
            "check_status": doc_status,
            "check_status_name": CHECK_STATUS_NAMES.get(doc_status, doc_status),
            "src_ok": doc_src_ok,
            "mat_ok": doc_mat_ok,
            "qty_ok": doc_qty_ok,
            "issue_count": issue_count,
            "times": {
                "req_created_at": _dt_str(_min_dt([r.created_at for r in reqs])),
                "req_approved_at": _dt_str(_max_dt([r.decided_at for r in reqs])),
                "out_doc_date": s(out_doc.doc_date),
                "out_synced_at": _dt_str(out_doc.created_at),
                "erp_modified_at": _dt_str(out_doc.erp_modified_at),
                "bound_at": _dt_str(_min_dt([r.created_at for r in bound_roots])),
                "signed_at": _dt_str(_max_dt([r.signed_at for r in bound_roots])),
                "return_event_at": _dt_str(_max_dt([e.created_at for e in return_events])),
                "in_doc_dates": in_doc_dates,
                "latest_in_doc_date": in_doc_dates[-1] if in_doc_dates else None,
                "allocated_at": _dt_str(_max_dt(all_alloc_times)),
            },
        }

    # ---- 孤立退库单兜底（既未核销到任何出库单、源单也不在在管出库单中的退库单） ----
    for tdoc in tl_docs:
        if tdoc.id in linked_tl_doc_ids:
            continue
        tlines = [ln for ln in lines_by_doc.get(tdoc.id, []) if D(ln.qty) > 0]
        if not tlines:
            continue
        handler_ids: set[int] = set()
        if tdoc.received_by:
            handler_ids.add(tdoc.received_by)
        if tdoc.source == "MANUAL" and tdoc.created_by:
            handler_ids.add(tdoc.created_by)
        for tln in tlines:
            for a in allocs_by_erp_line.get(tln.id, []):
                if a.created_by:
                    handler_ids.add(a.created_by)

        src_nos = sorted({(ln.src_bill_no or "").strip() for ln in tlines if (ln.src_bill_no or "").strip()})
        istatus = "ERP_INVALID" if not tdoc.erp_approved else ("SRC_MISMATCH" if src_nos else "UNALLOCATED")
        total_in_q = D(0)
        mat_rows = []
        for tln in tlines:
            m = mats_by_id.get(tln.material_id)
            q = D(tln.qty)
            total_in_q += q
            mat_rows.append({
                "material_id": tln.material_id,
                "material_code": m.code if m else "",
                "material_name": m.name if m else "",
                "spec": m.spec if m else None,
                "unit": m.unit if m else "",
                "out_line_nos": [],
                "in_out_doc": False,
                "out_qty": "0",
                "bound_qty": "0",
                "consumed_qty": "0",
                "loss_qty": "0",
                "reg_good_return_qty": "0",
                "reg_scrap_return_qty": "0",
                "reg_return_qty": "0",
                "in_qty": qs(q),
                "allocated_qty": qs(alloc_by_erp_line.get(tln.id, D(0))),
                "out_minus_in": qs(-q),
                "balance_qty": "0",
                "src_ok": False,
                "mat_ok": False,
                "qty_ok": False,
                "status": istatus,
                "status_name": CHECK_STATUS_NAMES.get(istatus, istatus),
                "in_refs": [{
                    "doc_id": tdoc.id,
                    "doc_no": tdoc.no,
                    "line_no": tln.line_no,
                    "doc_date": s(tdoc.doc_date),
                    "qty": qs(q),
                    "doc_line_qty": qs(q),
                    "allocated_qty": qs(alloc_by_erp_line.get(tln.id, D(0))),
                    "src_bill_no": tln.src_bill_no,
                    "src_matched": False,
                    "erp_approved": tdoc.erp_approved,
                }],
                "ledger_line_ids": [],
                "ledger_codes": [],
            })

        computed[tdoc.id] = {
            "erp_doc_id": tdoc.id,
            "erp_doc_no": tdoc.no,
            "doc_type": "TL",
            "erp_bill_type": tdoc.erp_bill_type,
            "doc_date": s(tdoc.doc_date),
            "period": period_of(tdoc.doc_date),
            "erp_doc_status": tdoc.erp_doc_status,
            "erp_doc_status_name": DOC_STATUS_NAMES.get(tdoc.erp_doc_status, tdoc.erp_doc_status) if tdoc.erp_doc_status else None,
            "erp_cancel_status": tdoc.erp_cancel_status,
            "erp_approved": tdoc.erp_approved,
            "remark": tdoc.remark,
            "req_nos": [],
            "req_ids": [],
            "projects": sorted({ln.project_code for ln in tlines if ln.project_code}),
            "applicants": [],
            "holders": [],
            "handler_ids": sorted(handler_ids),
            "handlers": [uname(uid) for uid in sorted(handler_ids) if uname(uid)],
            "in_docs": [{
                "doc_id": tdoc.id,
                "doc_no": tdoc.no,
                "doc_date": s(tdoc.doc_date),
                "erp_bill_type": tdoc.erp_bill_type,
                "erp_doc_status": tdoc.erp_doc_status,
                "erp_doc_status_name": DOC_STATUS_NAMES.get(tdoc.erp_doc_status, tdoc.erp_doc_status) if tdoc.erp_doc_status else None,
                "erp_cancel_status": tdoc.erp_cancel_status,
                "erp_cancel_status_name": CANCEL_STATUS_NAMES.get(tdoc.erp_cancel_status, tdoc.erp_cancel_status) if tdoc.erp_cancel_status else None,
                "erp_approved": tdoc.erp_approved,
                "src_bill_nos": src_nos,
                "src_matched": False,
                "link_status": "ERP_INVALID" if not tdoc.erp_approved else ("SRC_MISMATCH" if src_nos else "UNALLOCATED"),
                "link_status_name": LINK_STATUS_NAMES["ERP_INVALID" if not tdoc.erp_approved else ("SRC_MISMATCH" if src_nos else "UNALLOCATED")],
                "qty": qs(total_in_q),
                "allocated_qty": "0",
                "unallocated_qty": qs(total_in_q),
                "received": tdoc.received,
                "received_at": _dt_str(tdoc.received_at),
                "allocated_at": None,
                "allocated_by": None,
            }],
            "in_doc_count": 1,
            "materials": mat_rows,
            "material_count": len(mat_rows),
            "totals": {
                "out_qty": "0",
                "consumed_qty": "0",
                "reg_return_qty": "0",
                "in_qty": qs(total_in_q),
                "out_minus_in": qs(-total_in_q),
                "balance_qty": "0",
            },
            "check_status": istatus,
            "check_status_name": CHECK_STATUS_NAMES.get(istatus, istatus),
            "src_ok": False,
            "mat_ok": False,
            "qty_ok": False,
            "issue_count": len(mat_rows),
            "times": {
                "req_created_at": None,
                "req_approved_at": None,
                "out_doc_date": None,
                "out_synced_at": _dt_str(tdoc.created_at),
                "erp_modified_at": _dt_str(tdoc.erp_modified_at),
                "bound_at": None,
                "signed_at": None,
                "return_event_at": None,
                "in_doc_dates": [s(tdoc.doc_date)] if tdoc.doc_date else [],
                "latest_in_doc_date": s(tdoc.doc_date),
                "allocated_at": None,
            },
        }

    return computed


async def _sync_records(db: AsyncSession) -> tuple[dict, dict[int, dict]]:
    """刷新全部在管单据的对账快照与异常提醒待办，同时返回本次计算的详情供调用方复用。"""
    computed = await _compute_all(db)
    existing = {r.erp_doc_id: r for r in (await db.scalars(select(DocRecon))).all()}
    keepers = await users_with_role(db, "KEEPER")
    active_keeper_ids = {u.id for u in keepers}

    # 一次性预载现存 OPEN 的 RECON_CONFIRM 待办，避免循环内对数千条记录逐条查询 todo 表
    existing_open_todos = (
        await db.execute(
            select(Todo.user_id, Todo.ref_id).where(
                Todo.ref_type == "docrecon",
                Todo.kind == "RECON_CONFIRM",
                Todo.state == "OPEN",
                Todo.ref_id.is_not(None),
            )
        )
    ).all()
    open_todo_pairs: set[tuple[int, int]] = {(int(uid), int(rid)) for uid, rid in existing_open_todos}
    recs_with_open_confirm: set[int] = {int(rid) for _, rid in existing_open_todos}

    now = clock.now()
    new_rec_rows: list[dict] = []
    rec_meta: list[tuple[int, dict, str, int | None]] = []  # (doc_id, info, state, owner_id)
    created = 0
    issues = 0
    dirty = False
    for doc_id, info in computed.items():
        rec = existing.get(doc_id)
        # 若尚无人工认领，自动带入唯一或首位经手人作为默认归属；保持手工认领人不被覆盖
        auto_owner = None
        for hid in info["handler_ids"]:
            if hid in active_keeper_ids:
                auto_owner = hid
                break
        if auto_owner is None and info["handler_ids"]:
            auto_owner = info["handler_ids"][0]

        if rec is None:
            new_rec_rows.append({
                "erp_doc_id": doc_id,
                "erp_doc_no": info["erp_doc_no"],
                "doc_type": info["doc_type"],
                "period": info["period"],
                "owner_id": auto_owner,
                "check_status": info["check_status"],
                "src_ok": info["src_ok"],
                "mat_ok": info["mat_ok"],
                "qty_ok": info["qty_ok"],
                "issue_count": info["issue_count"],
                "state": "PENDING",
                "created_at": now,
                "updated_at": now,
            })
            rec_meta.append((doc_id, info, "PENDING", auto_owner))
            created += 1
            dirty = True
        else:
            if rec.erp_doc_no != info["erp_doc_no"]:
                rec.erp_doc_no = info["erp_doc_no"]
                dirty = True
            if rec.doc_type != info["doc_type"]:
                rec.doc_type = info["doc_type"]
                dirty = True
            if rec.period != info["period"]:
                rec.period = info["period"]
                dirty = True
            if rec.owner_id is None and auto_owner is not None:
                rec.owner_id = auto_owner
                dirty = True
            if rec.check_status != info["check_status"]:
                rec.check_status = info["check_status"]
                dirty = True
            if bool(rec.src_ok) != bool(info["src_ok"]):
                rec.src_ok = info["src_ok"]
                dirty = True
            if bool(rec.mat_ok) != bool(info["mat_ok"]):
                rec.mat_ok = info["mat_ok"]
                dirty = True
            if bool(rec.qty_ok) != bool(info["qty_ok"]):
                rec.qty_ok = info["qty_ok"]
                dirty = True
            if rec.issue_count != info["issue_count"]:
                rec.issue_count = info["issue_count"]
                dirty = True
            rec_meta.append((doc_id, info, rec.state, rec.owner_id))

    # 分批 multi-row INSERT 新增对账快照，一次查回主键 ID，避免数千次逐条 db.flush()
    rec_id_by_doc: dict[int, int] = {doc_id: rec.id for doc_id, rec in existing.items()}
    if new_rec_rows:
        for i in range(0, len(new_rec_rows), 1000):
            await db.execute(insert(DocRecon), new_rec_rows[i:i + 1000])
        new_doc_ids = [r["erp_doc_id"] for r in new_rec_rows]
        for i in range(0, len(new_doc_ids), 1000):
            for edid, rid in (
                await db.execute(
                    select(DocRecon.erp_doc_id, DocRecon.id).where(DocRecon.erp_doc_id.in_(new_doc_ids[i:i + 1000]))
                )
            ).all():
                rec_id_by_doc[int(edid)] = int(rid)

    todos_to_add: list[dict] = []
    for doc_id, info, rec_state, rec_owner_id in rec_meta:
        rec_id = rec_id_by_doc.get(doc_id)
        if rec_id is None:
            continue
        if info["issue_count"] > 0:
            issues += 1
            if rec_state == "PENDING":
                targets = set(info["handler_ids"])
                if rec_owner_id:
                    targets.add(rec_owner_id)
                if not targets:
                    targets = set(active_keeper_ids)
                title = (
                    f"单据对账异常待核对：{info['erp_doc_no']}"
                    f"（{CHECK_STATUS_NAMES.get(info['check_status'], info['check_status'])}）"
                )
                for uid in sorted(targets):
                    if (uid, rec_id) in open_todo_pairs:
                        continue
                    todos_to_add.append({
                        "user_id": uid,
                        "kind": "RECON_CONFIRM",
                        "title": title,
                        "ref_type": "docrecon",
                        "ref_id": rec_id,
                        "due_hours": 48,
                    })
                    open_todo_pairs.add((uid, rec_id))
                    recs_with_open_confirm.add(rec_id)
                    dirty = True
        else:
            if rec_id in recs_with_open_confirm:
                await close_todos(db, "docrecon", rec_id, ("RECON_CONFIRM",))
                recs_with_open_confirm.discard(rec_id)
                dirty = True

    if todos_to_add:
        await add_todos_bulk(db, todos_to_add)

    # 清理不再独立存在的记录（例如孤立退库单完成核销并入出库单组，或转为历史基线）
    stale_ids = [rec.id for doc_id, rec in existing.items() if doc_id not in computed]
    for sid in stale_ids:
        await close_todos(db, "docrecon", sid)
    if stale_ids:
        await db.execute(sql_delete(DocRecon).where(DocRecon.id.in_(stale_ids)))
        dirty = True

    if dirty:
        await db.flush()
    return {"checked": len(computed), "created": created, "issues": issues}, computed


async def run(db: AsyncSession) -> dict:
    """刷新全部在管单据的对账快照与异常提醒待办。"""
    stats, _ = await _sync_records(db)
    return stats


def _effective_handlers(rec: DocRecon, info: dict) -> set[int]:
    ids = set(info.get("handler_ids") or [])
    if rec.owner_id:
        ids.add(rec.owner_id)
    if rec.confirmed_by:
        ids.add(rec.confirmed_by)
    return ids


def _can_access_doc(user: User, rec: DocRecon, handlers: set[int]) -> bool:
    if has_perm(user, "recon:view_all"):
        return True
    if user.id in handlers:
        return True
    # 公共待认领池中的单据，领料对账员可见并可认领
    if not handlers and has_perm(user, "recon:confirm"):
        return True
    return False


async def _build_summary(
    db: AsyncSession,
    user: User,
    recs: list[DocRecon],
    computed: dict[int, dict],
    period: str = "",
    scope: str = "",
) -> dict:
    can_all = has_perm(user, "recon:view_all")
    eff_scope = (scope or "").strip().lower()
    if can_all:
        eff_scope = eff_scope or "all"
    else:
        eff_scope = "unclaimed" if eff_scope == "unclaimed" else "mine"

    unclaimed_docs = 0
    in_scope: list[DocRecon] = []
    for rec in recs:
        info = computed.get(rec.erp_doc_id)
        if not info:
            continue
        if period and rec.period != period:
            continue
        handlers = _effective_handlers(rec, info)
        if not handlers:
            unclaimed_docs += 1
        if eff_scope == "all":
            in_scope.append(rec)
        elif eff_scope == "unclaimed":
            if not handlers:
                in_scope.append(rec)
        elif user.id in handlers:
            in_scope.append(rec)

    total = len(in_scope)
    matched = sum(1 for r in in_scope if r.check_status == "MATCHED")
    in_use = sum(1 for r in in_scope if r.check_status == "IN_USE")
    issue_docs = sum(1 for r in in_scope if r.issue_count > 0)
    pending_confirm = sum(1 for r in in_scope if r.state == "PENDING")
    pending_close = sum(1 for r in in_scope if r.state == "CONFIRMED")
    closed_docs = sum(1 for r in in_scope if r.state == "CLOSED")

    pending_revs = list(
        (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == "PENDING"))).all()
    )
    if period:
        pending_reversals = 0
        target_ids = sorted({r.reverses_id for r in pending_revs if r.reverses_id})
        targets = (
            {ev.id: ev for ev in (await db.scalars(select(Event).where(Event.id.in_(target_ids)))).all()}
            if target_ids else {}
        )
        for r in pending_revs:
            target_ev = targets.get(r.reverses_id)
            if target_ev and period_of(target_ev.created_at) == period:
                pending_reversals += 1
    else:
        pending_reversals = len(pending_revs)

    return {
        "period": period or None,
        "scope": eff_scope,
        "can_view_all": can_all,
        "docs": total,
        "matched_docs": matched,
        "in_use_docs": in_use,
        "issue_docs": issue_docs,
        "unclosed_issue_docs": sum(1 for r in in_scope if r.issue_count > 0 and r.state != "CLOSED"),
        "pending_confirm": pending_confirm,
        "pending_close": pending_close,
        "closed_docs": closed_docs,
        "unclaimed_docs": unclaimed_docs,
        "pending_reversals": pending_reversals,
        "diff_rate": round(issue_docs / total * 100, 1) if total else None,
        "target": 2,
    }


async def list_doc_recons(
    db: AsyncSession,
    user: User,
    *,
    scope: str = "",
    period: str = "",
    state: str = "",
    check_status: str = "",
    owner_id: int | None = None,
    record_id: int | None = None,
    only_issues: bool = False,
    unclosed: bool = False,
    q: str = "",
    skip_sync: bool = False,
    page: int | None = None,
    page_size: int = 50,
    include_summary: bool = False,
) -> list[dict] | dict:
    """查询单据对账列表（含完整时间链、单对单关联、单下物料编码与数量对照）。"""
    require_perm(user, "recon:view")
    if skip_sync:
        computed = await _compute_all(db)
    else:
        _, computed = await _sync_records(db)
    recs = list((await db.scalars(select(DocRecon).order_by(DocRecon.period.desc(), DocRecon.id.desc()))).all())

    can_all = has_perm(user, "recon:view_all")
    eff_scope = (scope or "").strip().lower()
    if can_all:
        eff_scope = eff_scope or "all"
    else:
        eff_scope = "unclaimed" if eff_scope == "unclaimed" else "mine"

    users = {u.id: u.name for u in (await db.scalars(select(User))).all()}
    closed_periods_set: set[str] = set()

    for p, pc in (await list_period_closes(db)).items():
        if pc.get("closed"):
            closed_periods_set.add(p)

    kw = (q or "").strip().lower()
    matched_rows: list[tuple[DocRecon, dict, set[int], bool]] = []
    for rec in recs:
        if record_id is not None and rec.id != record_id:
            continue
        info = computed.get(rec.erp_doc_id)
        if not info:
            continue
        handlers = _effective_handlers(rec, info)
        is_unclaimed = len(handlers) == 0

        # 待办按对账记录主键定位。未指定范围时允许定位到可见的公共单，不放宽经手人范围。
        if record_id is not None and not scope:
            if not _can_access_doc(user, rec, handlers):
                continue
            if is_unclaimed and not can_all:
                eff_scope = "unclaimed"

        if eff_scope == "mine":
            if user.id not in handlers:
                continue
        elif eff_scope == "unclaimed":
            if not is_unclaimed:
                continue
        elif not can_all:
            continue

        if period and rec.period != period:
            continue
        if state and rec.state != state:
            continue
        if unclosed and rec.state == "CLOSED":
            continue
        if check_status and rec.check_status != check_status:
            continue
        if only_issues and rec.issue_count <= 0:
            continue
        if owner_id is not None and owner_id not in handlers:
            continue

        if kw:
            hay = " ".join(
                filter(
                    None,
                    [
                        rec.erp_doc_no,
                        info.get("remark"),
                        " ".join(info.get("req_nos") or []),
                        " ".join(info.get("projects") or []),
                        " ".join(info.get("applicants") or []),
                        " ".join(info.get("holders") or []),
                        " ".join(info.get("handlers") or []),
                        users.get(rec.owner_id),
                        users.get(rec.confirmed_by),
                        users.get(rec.closed_by),
                        " ".join(d["doc_no"] for d in info["in_docs"]),
                        " ".join(sn for d in info["in_docs"] for sn in d.get("src_bill_nos") or []),
                        " ".join(f"{m['material_code']} {m['material_name']}" for m in info["materials"]),
                    ],
                )
            ).lower()
            if kw not in hay:
                continue
        matched_rows.append((rec, info, handlers, is_unclaimed))

    paginated = page is not None
    total = len(matched_rows)
    if paginated:
        page_num = max(1, page or 1)
        size = min(max(page_size, 1), 500)
        start = (page_num - 1) * size
        page_slice = matched_rows[start:start + size]
    else:
        page_num = 1
        size = total
        page_slice = matched_rows

    out: list[dict] = []
    for rec, info, handlers, is_unclaimed in page_slice:
        is_p_closed = rec.period in closed_periods_set
        handler_names = [users[uid] for uid in sorted(handlers) if uid in users]
        times = {
            **info["times"],
            "claimed_at": _dt_str(rec.claimed_at),
            "confirmed_at": _dt_str(rec.confirmed_at),
            "closed_at": _dt_str(rec.closed_at),
        }
        out.append({
            **info,
            "id": rec.id,
            "owner_id": rec.owner_id,
            "owner": users.get(rec.owner_id),
            "handler_ids": sorted(handlers),
            "handlers": handler_names,
            "is_unclaimed": is_unclaimed,
            "state": rec.state,
            "state_name": STATE_NAMES.get(rec.state, rec.state),
            "confirmed_by_id": rec.confirmed_by,
            "confirmed_by": users.get(rec.confirmed_by),
            "confirmed_at": _dt_str(rec.confirmed_at),
            "confirm_note": rec.confirm_note,
            "closed_by_id": rec.closed_by,
            "closed_by": users.get(rec.closed_by),
            "closed_at": _dt_str(rec.closed_at),
            "close_note": rec.close_note,
            "period_closed": is_p_closed,
            "times": times,
            "can_claim": bool(is_unclaimed and has_perm(user, "recon:confirm") and not is_p_closed),
            "can_confirm": bool(
                rec.state == "PENDING"
                and not is_p_closed
                and has_perm(user, "recon:confirm")
                and (user.id in handlers or is_unclaimed or is_admin(user))
            ),
            "can_unconfirm": bool(
                rec.state == "CONFIRMED"
                and not is_p_closed
                and has_perm(user, "recon:confirm")
                and (user.id in handlers or is_admin(user))
            ),
            "can_close": bool(rec.state != "CLOSED" and not is_p_closed and has_perm(user, "recon:close")),
            "can_reopen": bool(rec.state in ("CONFIRMED", "CLOSED") and not is_p_closed and has_perm(user, "recon:close")),
        })
    if paginated:
        res: dict = {"items": out, "total": total, "page": page_num, "page_size": size}
        if include_summary:
            res["summary"] = await _build_summary(db, user, recs, computed, period=period, scope=eff_scope)
        return res
    return out


async def summary(
    db: AsyncSession,
    user: User,
    period: str = "",
    scope: str = "",
    *,
    skip_sync: bool = False,
) -> dict:
    """对账与关账汇总态势（按岗位数据范围统计）。"""
    require_perm(user, "recon:view")
    if skip_sync:
        computed = await _compute_all(db)
    else:
        _, computed = await _sync_records(db)
    recs = list((await db.scalars(select(DocRecon))).all())
    return await _build_summary(db, user, recs, computed, period=period, scope=scope)


async def claim_doc(db: AsyncSession, op: User, rec: DocRecon) -> DocRecon:
    """领料对账员从公共待认领池认领单据归属本人。"""
    require_perm(op, "recon:confirm")
    if await period_closed(db, date.fromisoformat(f"{rec.period}-01")):
        raise BizError(f"{rec.period} 已月度关账，不能修改")
    computed = await _compute_all(db)
    info = computed.get(rec.erp_doc_id)
    handlers = _effective_handlers(rec, info or {})
    if handlers and op.id not in handlers and not is_admin(op):
        raise BizError("该单据已有对应经手领料对账员，无需重复认领")
    rec.owner_id = op.id
    rec.claimed_at = clock.now()
    await db.flush()
    return rec


async def confirm_doc(db: AsyncSession, op: User, rec: DocRecon, note: str | None = None) -> DocRecon:
    """领料对账员核对后点击「确认对账」，流转给关账复核员决定是否关账。"""
    require_perm(op, "recon:confirm")
    if rec.state == "CLOSED":
        raise BizError("该单据已关账，无需再确认对账")
    if await period_closed(db, date.fromisoformat(f"{rec.period}-01")):
        raise BizError(f"{rec.period} 已月度关账，不能修改")
    computed = await _compute_all(db)
    info = computed.get(rec.erp_doc_id)
    handlers = _effective_handlers(rec, info or {})
    if handlers and op.id not in handlers and not is_admin(op):
        raise forbid("仅该单据的经手领料对账员可确认对账")
    if rec.owner_id is None:
        rec.owner_id = op.id
        rec.claimed_at = rec.claimed_at or clock.now()
    rec.state = "CONFIRMED"
    rec.confirmed_by = op.id
    rec.confirmed_at = clock.now()
    rec.confirm_note = (note or "").strip()[:255] or None
    await close_todos(db, "docrecon", rec.id, ("RECON_CONFIRM",))
    fin_pool = await users_with_role(db, "FINANCE")
    status_lbl = CHECK_STATUS_NAMES.get(rec.check_status, rec.check_status)
    title = f"单据对账待关账：{rec.erp_doc_no}（{status_lbl} · {op.name} 已确认）"
    for f in fin_pool:
        await add_todo(db, f.id, "RECON_CLOSE", title, "docrecon", rec.id, dedupe=True)
    await db.flush()
    return rec


async def unconfirm_doc(db: AsyncSession, op: User, rec: DocRecon) -> DocRecon:
    """领料对账员在财务关账前撤回对账确认。"""
    require_perm(op, "recon:confirm")
    if rec.state != "CONFIRMED":
        raise BizError("仅「待财务关账」状态的单据可撤回确认")
    if await period_closed(db, date.fromisoformat(f"{rec.period}-01")):
        raise BizError(f"{rec.period} 已月度关账，不能撤回")
    computed = await _compute_all(db)
    info = computed.get(rec.erp_doc_id)
    handlers = _effective_handlers(rec, info or {})
    if op.id not in handlers and not is_admin(op):
        raise forbid("仅该单据的经手领料对账员可撤回对账确认")
    rec.state = "PENDING"
    rec.confirmed_by = None
    rec.confirmed_at = None
    await close_todos(db, "docrecon", rec.id, ("RECON_CLOSE",))
    await db.flush()
    return rec


async def close_doc(db: AsyncSession, op: User, rec: DocRecon, note: str | None = None) -> DocRecon:
    """关账复核员自主决定对单据执行关账（不因合理差异硬拦截）。"""
    require_perm(op, "recon:close", msg="仅关账复核员可执行单据关账")
    if rec.state == "CLOSED":
        raise BizError(f"单据 {rec.erp_doc_no} 已关账")
    if await period_closed(db, date.fromisoformat(f"{rec.period}-01")):
        raise BizError(f"{rec.period} 已月度关账")
    rec.state = "CLOSED"
    rec.closed_by = op.id
    rec.closed_at = clock.now()
    rec.close_note = (note or "").strip()[:255] or None
    await close_todos(db, "docrecon", rec.id)
    if rec.owner_id and rec.owner_id != op.id:
        await notify(db, rec.owner_id, f"关账复核员 {op.name} 已关账单据 {rec.erp_doc_no}", "docrecon", rec.id)
    await db.flush()
    return rec


async def close_docs_batch(db: AsyncSession, op: User, ids: list[int], note: str | None = None) -> list[DocRecon]:
    """关账复核员批量逐单关账（整批原子生效）。"""
    require_perm(op, "recon:close", msg="仅关账复核员可执行单据关账")
    uniq = list(dict.fromkeys(int(i) for i in ids))
    if not uniq:
        raise BizError("请至少选择一张要关账的单据")
    closed: list[DocRecon] = []
    async with db.begin_nested():
        for rid in uniq:
            rec = await db.get(DocRecon, rid)
            if not rec:
                raise BizError(f"对账记录 #{rid} 不存在", 404)
            if rec.state == "CLOSED":
                continue
            closed.append(await close_doc(db, op, rec, note))
    return closed


async def reopen_doc(db: AsyncSession, op: User, rec: DocRecon, note: str | None = None) -> DocRecon:
    """关账复核员退回重对（待关账 → 待对账）或撤销单据关账（已关账 → 待对账，限未月度关账月份）。"""
    require_perm(op, "recon:close", msg="仅关账复核员可执行退回或撤销关账")
    if rec.state == "PENDING":
        raise BizError("该单据已处于待对账状态")
    if await period_closed(db, date.fromisoformat(f"{rec.period}-01")):
        raise BizError(f"{rec.period} 已月度总关账，不可撤销单据关账")
    was_closed = rec.state == "CLOSED"
    reason = (note or "").strip()[:255] or None
    rec.state = "PENDING"
    rec.closed_by = None
    rec.closed_at = None
    rec.close_note = reason
    rec.confirmed_by = None
    rec.confirmed_at = None
    await close_todos(db, "docrecon", rec.id, ("RECON_CLOSE",))
    if rec.owner_id and rec.owner_id != op.id:
        act = "撤销关账并退回重对" if was_closed else "退回重新对账"
        suffix = f"（{reason}）" if reason else ""
        await notify(db, rec.owner_id, f"关账复核员 {op.name} 将单据 {rec.erp_doc_no} {act}{suffix}", "docrecon", rec.id)
    await db.flush()
    return rec


async def close_period(db: AsyncSession, op: User, period: str) -> dict:
    """月末总关账：仅可关闭已结束月份，要求当月及之前无待复核冲销，且全部单据已由关账复核员逐单关账。"""
    require_perm(op, "recon:close", msg="仅关账复核员可执行月末关账")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period or ""):
        raise BizError("关账月份格式应为 YYYY-MM，如 2026-11")
    if period >= period_of(clock.today()):
        raise BizError("只能关已结束的月份")
    pending_revs = []
    for r in (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == "PENDING"))).all():
        target_ev = await db.get(Event, r.reverses_id)
        if target_ev and period_of(target_ev.created_at) <= period:
            pending_revs.append(r)
    if pending_revs:
        raise BizError(f"{period} 及之前还有 {len(pending_revs)} 笔待复核的冲销，请先由具有关账复核权限的人员处理")
    await run(db)
    unclosed = list(
        (
            await db.scalars(
                select(DocRecon)
                .where(DocRecon.period <= period, DocRecon.state != "CLOSED")
                .order_by(DocRecon.period, DocRecon.id)
            )
        ).all()
    )
    if unclosed:
        sample = "、".join(r.erp_doc_no for r in unclosed[:3])
        more = f" 等 {len(unclosed)} 张" if len(unclosed) > 3 else ""
        raise BizError(f"{period} 及之前还有 {len(unclosed)} 张单据未逐单关账（{sample}{more}），请先完成单据关账后再月结")
    pc = await set_period_close(db, period, closed=True, closed_by=op.id, closed_at=clock.now())
    await close_todos(db, "period", int(period.replace("-", "")))
    return pc

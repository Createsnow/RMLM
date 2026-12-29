"""单据级对账与逐单/月度关账引擎。

核心口径（业务与财务对齐版）：
1. 出库单（LL / AB）有对应真实申请的有效一级领用行后，整单纳入对账；
   退库单（TL）通过源单或核销分摊随出库单核对，未关联的退库单不单独纳入；
2. 领料对账员（KEEPER）只看本人经手的单据（接单/绑定人、退库核销人或已认领归属本人），
   待对账且无有效经手人的单据进入公共待认领池，保留离岗人员的经手历史；
   核对两大核心：① 单对单（其他入库单源单号是否对得上绑定的其他出库单）；
   ② 单下物料编码对物料编码、数量对数量（三方对照：出库量 / 中台已耗用 / 退库入库量 / 结存）；
   核对后点击「确认对账」流转给关账复核员；
3. 关账复核员（FINANCE）查看全部单据对账信息（含完整时间链、单对单、物料编码与数量对照），
   自主决定逐单「关账」（不因合理差异硬拦截）或「退回重对」，并在当月单据均逐单关账且无待审冲销后执行月末总关账。
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, insert, or_, select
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
from ....platform.common import (
    D, add_todos_bulk, close_todo_ids, close_todos, close_todos_bulk, kv_get, kv_list, kv_set, notify, period_of, qs,
)
from ....platform.k3cloud import CANCEL_STATUS_NAMES, DOC_STATUS_NAMES
from ....platform.policies import has_perm, is_admin, require_perm
from ....platform.policies.eligibility import eligible_ids
from ....platform.queries import doc_source_scopes, list_period_closes, managed_recon_doc_ids, period_closed, set_period_close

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


_OUT_OF_SCOPE = "该单据没有有效申请绑定，已不在对账关账范围内"


def managed_records() -> Select:
    """只使用当前有申请绑定的快照，范围外历史记录保留备查。"""
    return select(DocRecon).where(DocRecon.erp_doc_id.in_(managed_recon_doc_ids()))


async def _require_managed(db: AsyncSession, rec: DocRecon) -> None:
    if await db.scalar(managed_recon_doc_ids().where(ErpLine.doc_id == rec.erp_doc_id)) is None:
        raise BizError(_OUT_OF_SCOPE)


async def _compute_all(db: AsyncSession, *, handler_doc_ids: set[int] | None = None) -> dict[int, dict]:
    """以已绑定申请的出库单为单位核对整单及关联退库单。

    返回 {erp_doc.id: detail_dict}。推送鉴权传入 handler_doc_ids 时只需经手关系，不计算金额、物料及差异详情。
    """
    # 按主单筛选，不能只拿绑定过的行，否则会漏掉同一出库单中未配单的物料。
    managed = managed_recon_doc_ids()
    if handler_doc_ids is not None:
        managed = managed.where(ErpLine.doc_id.in_(handler_doc_ids))
    scope = or_(ErpDoc.id.in_(managed), ErpDoc.doc_type == "TL")
    docs = list((await db.scalars(
        select(ErpDoc).options(noload(ErpDoc.lines)).where(scope).order_by(ErpDoc.doc_date.desc(), ErpDoc.id.desc())
    )).all())
    out_docs = [d for d in docs if d.doc_type in ("LL", "AB")]
    if not out_docs:
        return {}
    doc_by_id = {d.id: d for d in docs}

    all_erp_lines = list((await db.scalars(
        select(ErpLine).join(ErpDoc, ErpDoc.id == ErpLine.doc_id).where(scope)
        .order_by(ErpLine.doc_id, ErpLine.line_no, ErpLine.id)
    )).all())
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
    for a in live_allocs:
        alloc_by_erp_line[a.erp_line_id] += D(a.qty)
        allocs_by_event[a.event_id].append(a)

    scopes = await doc_source_scopes(db, docs, lines_by_doc, alloc_by_erp_line)

    tl_docs = [d for d in docs if d.doc_type == "TL" and not scopes[d.id]["history_source_only"]]

    # 预加载台账、申请、事件、物料、项目、用户（仅按实际引用 ID 加载，避免全表扫 20 万+ 物料）
    ledger_query = (
        select(LedgerLine)
        .join(Requisition, Requisition.id == LedgerLine.requisition_id)
        .options(noload(LedgerLine.events))
        .where(LedgerLine.voided.is_(False))
        .order_by(LedgerLine.id)
    )
    if handler_doc_ids is not None:
        # 单条提醒也要覆盖子行的退库核销人，但无需读取其他主单的整套台账及事件。
        roots = (
            select(LedgerLine.id)
            .join(ErpLine, ErpLine.id == LedgerLine.erp_line_id)
            .where(ErpLine.doc_id.in_(handler_doc_ids), LedgerLine.level == 1, LedgerLine.voided.is_(False))
        )
        ledger_query = ledger_query.where(or_(LedgerLine.id.in_(roots), LedgerLine.root_id.in_(roots)))
    all_ledgers = list((await db.scalars(ledger_query)).all())
    roots_by_erp_line: dict[int, list[LedgerLine]] = defaultdict(list)
    ledgers_by_root: dict[int, list[LedgerLine]] = defaultdict(list)
    for ll in all_ledgers:
        rid = ll.root_id or ll.id
        ledgers_by_root[rid].append(ll)
        if ll.level == 1 and ll.erp_line_id:
            roots_by_erp_line[ll.erp_line_id].append(ll)

    event_query = select(Event).where(Event.status == "EFFECTIVE", Event.etype != "REVERSAL").order_by(Event.id)
    if handler_doc_ids is not None:
        event_query = event_query.where(Event.line_id.in_([ll.id for ll in all_ledgers]), Event.etype.in_(("RETURN", "SCRAP")))
    all_events = list((await db.scalars(event_query)).all())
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
        if handler_doc_ids is None and needed_mat_ids else {}
    )
    needed_proj_ids = {ll.project_id for ll in all_ledgers}
    projs_by_id = (
        {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(needed_proj_ids)))).all()}
        if handler_doc_ids is None and needed_proj_ids else {}
    )
    users_by_id = {u.id: u for u in (await db.scalars(select(User))).all()} if handler_doc_ids is None else {}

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

    computed: dict[int, dict] = {}

    for out_doc in out_docs:
        # 金蝶删除已绑定明细时镜像数量置零，保留该行才能与原领用量核出差异。
        out_lines = [ln for ln in lines_by_doc.get(out_doc.id, []) if D(ln.qty) > 0 or ln.id in roots_by_erp_line]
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

        for tdid in tl_lines_by_tdoc:
            if doc_by_id[tdid].received_by:
                handler_ids.add(doc_by_id[tdid].received_by)
        if handler_doc_ids is not None:
            computed[out_doc.id] = {"handler_ids": handler_ids}
            continue

        # ---- 单对单（其他入库单 vs 绑定其他出库单）校验 ----
        in_docs_out: list[dict] = []
        doc_src_ok = True
        link_issue_count = 0
        for tdid, tlines in sorted(tl_lines_by_tdoc.items(), key=lambda kv: (doc_by_id[kv[0]].doc_date, kv[0])):
            tdoc = doc_by_id[tdid]
            tlines.sort(key=lambda x: (x.line_no, x.id))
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

    return computed


async def on_line_bound(db: AsyncSession, doc_id: int, line_id: int, op: User | None) -> None:
    """首次有效绑定或撤绑后重新纳入时，旧快照只能留档，不能替新业务确认或关账。"""
    rec = await db.scalar(select(DocRecon).where(DocRecon.erp_doc_id == doc_id).with_for_update())
    if rec is None:
        return
    others = managed_recon_doc_ids().where(ErpLine.doc_id == doc_id, LedgerLine.id != line_id)
    if await db.scalar(others) is not None:
        return
    if rec.owner_id or rec.state != "PENDING" or rec.confirm_note or rec.close_note:
        # doc_recon 每张主单只有一条记录。以本次新领用行区分每次重新纳入的历史。
        prior = {col.name: getattr(rec, col.name) for col in DocRecon.__table__.columns}
        handover_key = f"recon_handover:{rec.id}"
        if handovers := await kv_get(db, handover_key):
            prior["handovers"] = handovers
            await kv_set(db, handover_key, [], updated_by=op.id if op else None)
        await kv_set(
            db, f"recon_archive:{rec.id}:{line_id}",
            {key: _dt_str(v) if isinstance(v, datetime) else v for key, v in prior.items()},
            updated_by=op.id if op else None,
        )
    await close_todos_bulk(db, "docrecon", [rec.id], ("RECON_CONFIRM", "RECON_CLOSE"))
    rec.state = "PENDING"
    rec.owner_id = rec.claimed_at = None
    rec.confirmed_by = rec.confirmed_at = rec.confirm_note = None
    rec.closed_by = rec.closed_at = rec.close_note = None
    await db.flush()


async def retire_unmanaged_todos(db: AsyncSession) -> dict:
    """退出正式对账的单据只销项待办，保留快照、人工记录和普通通知。"""
    task_kinds = ("RECON_CONFIRM", "RECON_CLOSE")
    stale_ids = list((await db.scalars(
        select(Todo.ref_id)
        .join(DocRecon, DocRecon.id == Todo.ref_id)
        .where(
            Todo.ref_type == "docrecon",
            Todo.state == "OPEN",
            or_(Todo.kind.in_(task_kinds), (Todo.kind == "NOTICE") & Todo.title.startswith("【三级挂账】")),
            DocRecon.erp_doc_id.not_in(managed_recon_doc_ids()),
        )
        .distinct()
    )).all())
    if stale_ids:
        await close_todos_bulk(db, "docrecon", stale_ids, task_kinds)
    return {"retired_docs": len(stale_ids)}


@dataclass
class _Pools:
    users: dict[int, User]
    eligible: set[int]
    confirmers: set[int]
    keepers: set[int]
    finance: set[int]
    closed_periods: set[str]


async def _pools(db: AsyncSession) -> _Pools:
    """办理权限与日常派单岗位分开，管理员可兜底，不默认接收全部业务待办。"""
    users = {u.id: u for u in await db.scalars(select(User))}
    active = (await eligible_ids(db)) & users.keys()
    confirmers = {uid for uid in active if has_perm(users[uid], "recon:confirm")}
    keepers = {uid for uid in confirmers if "KEEPER" in users[uid].role_set}
    finance = {uid for uid in active if "FINANCE" in users[uid].role_set and has_perm(users[uid], "recon:close")}
    closed = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}
    admins = {uid for uid in active if is_admin(users[uid])}
    return _Pools(users, active, confirmers, keepers or admins, finance or admins, closed)


def _history(rec: DocRecon, info: dict) -> set[int]:
    ids = set(info["handler_ids"])
    ids.update(uid for uid in (rec.owner_id, rec.confirmed_by) if uid)
    return ids


def _pending(rec: DocRecon, pools: _Pools) -> bool:
    return rec.state == "PENDING" and rec.period not in pools.closed_periods


def _effective_handlers(rec: DocRecon, info: dict, pools: _Pools) -> set[int]:
    # 只有待对账的在管单据可移交。离岗不改变确认、关账记录的历史归属。
    ids = _history(rec, info)
    return ids & pools.confirmers if _pending(rec, pools) else ids


async def _sync_tasks(db: AsyncSession, records: list[DocRecon], computed: dict, pools: _Pools) -> None:
    """一次核对本批一级待办。只销项无效收件人及其升级链，补派沿用原截止时间。"""
    rec_ids = {r.id for r in records}
    if not rec_ids:
        return
    previous = defaultdict(list)
    query = select(Todo.id, Todo.ref_id, Todo.user_id, Todo.kind, Todo.due_at, Todo.created_at).where(
        Todo.ref_type == "docrecon", Todo.state == "OPEN", Todo.level == 1,
        Todo.kind.in_(("RECON_CONFIRM", "RECON_CLOSE")),
    ).order_by(Todo.id)
    if len(rec_ids) < 500:
        query = query.where(Todo.ref_id.in_(rec_ids))
    for t in await db.execute(query):
        if t.ref_id in rec_ids:
            previous[t.ref_id].append(t)

    stale, missing = [], []
    for rec in records:
        info = computed.get(rec.erp_doc_id)
        kind, targets, title = None, set(), ""
        if rec.state == "CONFIRMED" and rec.period not in pools.closed_periods:
            kind, targets = "RECON_CLOSE", pools.finance
            op = pools.users.get(rec.confirmed_by)
            title = (f"单据对账待关账：{rec.erp_doc_no}（{CHECK_STATUS_NAMES.get(rec.check_status, rec.check_status)}"
                     f" · {op.name if op else '经办人'} 已确认）")
        elif info and _pending(rec, pools) and rec.issue_count:
            kind = "RECON_CONFIRM"
            targets = _effective_handlers(rec, info, pools) or pools.keepers
            title = f"单据对账异常待核对：{rec.erp_doc_no}（{CHECK_STATUS_NAMES.get(rec.check_status, rec.check_status)}）"
        keep = set()
        due_at = None
        created_at = None
        for task in previous[rec.id]:
            if task.kind == kind and task.created_at:
                created_at = min(created_at or task.created_at, task.created_at)
            if task.kind == kind and task.due_at:
                due_at = min(due_at or task.due_at, task.due_at)
            if task.kind != kind or task.user_id not in targets or task.user_id in keep:
                stale.append(task.id)
            else:
                keep.add(task.user_id)
        for uid in sorted(targets - keep):
            missing.append(dict(user_id=uid, kind=kind, title=title, ref_type="docrecon", ref_id=rec.id,
                                due_at=due_at, created_at=created_at, due_hours=48 if kind == "RECON_CONFIRM" else None))
    if stale:
        await close_todo_ids(db, stale)
    if missing:
        await add_todos_bulk(db, missing)


async def sync_assignments(db: AsyncSession) -> None:
    """人员变更只核对在途待办，无需重算全量物料、金额及差额。"""
    records = list(await db.scalars(managed_records().where(or_(
        (DocRecon.state == "PENDING") & (DocRecon.issue_count > 0),
        DocRecon.state == "CONFIRMED",
    ))))
    if not records:
        return
    pending = {r.erp_doc_id for r in records if r.state == "PENDING"}
    info = await _compute_all(db, handler_doc_ids=pending) if pending else {}
    await _sync_tasks(db, records, info, await _pools(db))


async def _sync_records(db: AsyncSession, pools: _Pools | None = None) -> tuple[dict, dict[int, dict]]:
    """刷新全部在管单据的对账快照与异常提醒待办，同时返回本次计算的详情供调用方复用。"""
    computed = await _compute_all(db)
    existing = {r.erp_doc_id: r for r in (await db.scalars(managed_records())).all()}
    pools = pools or await _pools(db)

    await retire_unmanaged_todos(db)

    now = clock.now()
    new_rec_rows: list[dict] = []
    created = 0
    issues = 0
    dirty = False
    for doc_id, info in computed.items():
        rec = existing.get(doc_id)
        # 若尚无人工认领，自动带入唯一或首位经手人作为默认归属；保持手工认领人不被覆盖
        active = set(info["handler_ids"]) & pools.confirmers
        auto_owner = min(active & pools.keepers or active, default=None)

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
            if _pending(rec, pools) and rec.owner_id is None and auto_owner is not None:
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
        issues += int(info["issue_count"] > 0)

    # 分批 multi-row INSERT 新增对账快照，一次查回主键 ID，避免数千次逐条 db.flush()
    if new_rec_rows:
        for i in range(0, len(new_rec_rows), 1000):
            batch = new_rec_rows[i:i + 1000]
            await db.execute(insert(DocRecon), batch)
            for rec in await db.scalars(select(DocRecon).where(DocRecon.erp_doc_id.in_(
                [row["erp_doc_id"] for row in batch]
            ))):
                existing[rec.erp_doc_id] = rec
    if dirty:
        await db.flush()
    await _sync_tasks(db, list(existing.values()), computed, pools)
    return {"checked": len(computed), "created": created, "issues": issues}, computed


async def run(db: AsyncSession) -> dict:
    """刷新全部在管单据的对账快照与异常提醒待办。"""
    stats, _ = await _sync_records(db)
    return stats


async def _managed_info(db: AsyncSession, rec: DocRecon) -> dict:
    # 仍保留的旧快照不能替代当前有效申请绑定。
    info = (await _compute_all(db, handler_doc_ids={rec.erp_doc_id})).get(rec.erp_doc_id)
    if info is None:
        raise BizError(_OUT_OF_SCOPE)
    return info


def _can_access_doc(user: User, rec: DocRecon, handlers: set[int], pools: _Pools) -> bool:
    if user.id not in pools.eligible or not has_perm(user, "recon:view"):
        return False
    return (has_perm(user, "recon:view_all") or user.id in handlers
            or (_pending(rec, pools) and not handlers and user.id in pools.confirmers))


async def build_view_filter(db: AsyncSession, records: list[DocRecon]) -> Callable[[User, int], bool]:
    """一批卡片共享一次经手关系计算。没有在管快照不能当成公共待认领单。"""
    computed = await _compute_all(db, handler_doc_ids={r.erp_doc_id for r in records})
    pools = await _pools(db)
    by_id = {
        r.id: (r, _effective_handlers(r, computed[r.erp_doc_id], pools))
        for r in records if r.erp_doc_id in computed
    }

    def can_view(user: User, record_id: int) -> bool:
        row = by_id.get(record_id)
        return bool(row and _can_access_doc(user, *row, pools))

    return can_view


async def _build_summary(
    db: AsyncSession,
    user: User,
    recs: list[DocRecon],
    computed: dict[int, dict],
    pools: _Pools,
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
        handlers = _effective_handlers(rec, info, pools)
        if not _can_access_doc(user, rec, handlers, pools):
            continue
        unclaimed = _pending(rec, pools) and not handlers
        if unclaimed:
            unclaimed_docs += 1
        if eff_scope == "all":
            in_scope.append(rec)
        elif eff_scope == "unclaimed":
            if unclaimed:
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
    pools = await _pools(db)
    if user.id not in pools.eligible:
        raise forbid("账号已不具备对账资格")
    if skip_sync:
        computed = await _compute_all(db)
    else:
        _, computed = await _sync_records(db, pools)
    recs = list((await db.scalars(managed_records().order_by(DocRecon.period.desc(), DocRecon.id.desc()))).all())

    can_all = has_perm(user, "recon:view_all")
    eff_scope = (scope or "").strip().lower()
    if can_all:
        eff_scope = eff_scope or "all"
    else:
        eff_scope = "unclaimed" if eff_scope == "unclaimed" else "mine"

    users = {uid: u.name for uid, u in pools.users.items()}

    kw = (q or "").strip().lower()
    # 已移交的认领人只供历史查询，不能据此继续办理或接收通知。
    prior_owners = {
        key: {item["previous"] for item in rows}
        for key, rows in (await kv_list(db, "recon_handover:")).items() if rows
    }
    matched_rows: list[tuple[DocRecon, dict, set[int], bool]] = []
    for rec in recs:
        if record_id is not None and rec.id != record_id:
            continue
        info = computed.get(rec.erp_doc_id)
        if not info:
            continue
        handlers = _effective_handlers(rec, info, pools)
        is_unclaimed = _pending(rec, pools) and not handlers
        if not _can_access_doc(user, rec, handlers, pools):
            continue

        # 待办按对账记录主键定位。未指定范围时允许定位到可见的公共单，不放宽经手人范围。
        if record_id is not None and not scope:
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
        previous = prior_owners.get(str(rec.id), set())
        if owner_id is not None and owner_id not in previous and owner_id not in _history(rec, info):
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
                        " ".join(users[uid] for uid in previous if uid in users),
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
        is_p_closed = rec.period in pools.closed_periods
        history_ids = _history(rec, info) | prior_owners.get(str(rec.id), set())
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
            "historical_handlers": [users[uid] for uid in sorted(history_ids - handlers) if uid in users],
            "needs_handover": bool(is_unclaimed and history_ids),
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
            res["summary"] = await _build_summary(db, user, recs, computed, pools, period=period, scope=eff_scope)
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
    pools = await _pools(db)
    if user.id not in pools.eligible:
        raise forbid("账号已不具备对账资格")
    if skip_sync:
        computed = await _compute_all(db)
    else:
        _, computed = await _sync_records(db, pools)
    recs = list((await db.scalars(managed_records())).all())
    return await _build_summary(db, user, recs, computed, pools, period=period, scope=scope)


async def _claim(db: AsyncSession, rec: DocRecon, op: User) -> None:
    """移交仅变更在途责任，保留原认领人、原认领时间及接替记录。"""
    if rec.owner_id == op.id and rec.claimed_at:
        return
    now = clock.now()
    if rec.owner_id and rec.owner_id != op.id:
        key = f"recon_handover:{rec.id}"
        history = await kv_get(db, key, [])
        history.append({"previous": rec.owner_id, "claimed_at": _dt_str(rec.claimed_at),
                        "successor": op.id, "at": _dt_str(now)})
        await kv_set(db, key, history, updated_by=op.id)
    rec.owner_id, rec.claimed_at = op.id, now


async def claim_doc(db: AsyncSession, op: User, rec: DocRecon) -> DocRecon:
    """仅在有效经办人为空时开放待认领池，管理员可手工接管未结单据。"""
    require_perm(op, "recon:confirm")
    await db.refresh(rec, with_for_update=True)
    pools = await _pools(db)
    if op.id not in pools.confirmers:
        raise forbid("当前账号不可认领对账单据")
    if not _pending(rec, pools):
        raise BizError("只能认领未关账月份的待对账单据")
    info = await _managed_info(db, rec)
    handlers = _effective_handlers(rec, info, pools)
    if handlers and rec.owner_id != op.id and not is_admin(op):
        raise BizError("该单据已有对应经手领料对账员，无需重复认领")
    await _claim(db, rec, op)
    await db.flush()
    await _sync_tasks(db, [rec], {rec.erp_doc_id: info}, pools)
    return rec


async def confirm_doc(db: AsyncSession, op: User, rec: DocRecon, note: str | None = None) -> DocRecon:
    """锁定读后重验状态，重复提交不会覆盖首位确认人的时间或备注。"""
    require_perm(op, "recon:confirm")
    await db.refresh(rec, with_for_update=True)
    pools = await _pools(db)
    handlers = _effective_handlers(rec, await _managed_info(db, rec), pools)
    if op.id not in pools.confirmers or (handlers and op.id not in handlers and not is_admin(op)):
        raise forbid("仅该单据的经手领料对账员可确认对账")
    if rec.state == "CLOSED":
        raise BizError("该单据已关账，无需再确认对账")
    if rec.state != "PENDING":
        raise BizError("该单据已确认对账，已保留首次确认人及备注。如需更正，请先撤回确认。", 409)
    if rec.period in pools.closed_periods:
        raise BizError(f"{rec.period} 已月度关账，不能修改")
    if rec.owner_id not in pools.confirmers:
        await _claim(db, rec, op)
    rec.state = "CONFIRMED"
    rec.confirmed_by = op.id
    rec.confirmed_at = clock.now()
    rec.confirm_note = (note or "").strip()[:255] or None
    await db.flush()
    await _sync_tasks(db, [rec], {}, pools)
    return rec


async def unconfirm_doc(db: AsyncSession, op: User, rec: DocRecon) -> DocRecon:
    """领料对账员在财务关账前撤回对账确认。"""
    require_perm(op, "recon:confirm")
    await db.refresh(rec, with_for_update=True)
    if rec.state != "CONFIRMED":
        raise BizError("仅「待财务关账」状态的单据可撤回确认")
    if await period_closed(db, date.fromisoformat(f"{rec.period}-01")):
        raise BizError(f"{rec.period} 已月度关账，不能撤回")
    pools = await _pools(db)
    info = await _managed_info(db, rec)
    handlers = _effective_handlers(rec, info, pools)
    if op.id not in pools.confirmers or (op.id not in handlers and not is_admin(op)):
        raise forbid("仅该单据的经手领料对账员可撤回对账确认")
    rec.state = "PENDING"
    rec.confirmed_by = None
    rec.confirmed_at = None
    await db.flush()
    await _sync_tasks(db, [rec], {rec.erp_doc_id: info}, pools)
    return rec


async def close_doc(db: AsyncSession, op: User, rec: DocRecon, note: str | None = None) -> DocRecon:
    """关账复核员自主决定对单据执行关账（不因合理差异硬拦截）。"""
    require_perm(op, "recon:close", msg="仅关账复核员可执行单据关账")
    await _require_managed(db, rec)
    await db.refresh(rec, with_for_update=True)
    return await _close_managed_doc(db, op, rec, note, await _pools(db))


async def _close_managed_doc(db: AsyncSession, op: User, rec: DocRecon, note: str | None, pools: _Pools) -> DocRecon:
    if rec.state == "CLOSED":
        raise BizError(f"单据 {rec.erp_doc_no} 已关账")
    if await period_closed(db, date.fromisoformat(f"{rec.period}-01")):
        raise BizError(f"{rec.period} 已月度关账")
    rec.state = "CLOSED"
    rec.closed_by = op.id
    rec.closed_at = clock.now()
    rec.close_note = (note or "").strip()[:255] or None
    await close_todos(db, "docrecon", rec.id)
    if rec.owner_id in pools.confirmers and rec.owner_id != op.id:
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
    pools = await _pools(db)
    async with db.begin_nested():
        for i in range(0, len(uniq), 500):
            batch = uniq[i:i + 500]
            rows = await db.scalars(managed_records().where(DocRecon.id.in_(batch)).order_by(DocRecon.id)
                                    .with_for_update().execution_options(populate_existing=True))
            records = {rec.id: rec for rec in rows}
            for rid in batch:
                rec = records.get(rid)
                if not rec:
                    if not await db.get(DocRecon, rid):
                        raise BizError(f"对账记录 #{rid} 不存在", 404)
                    raise BizError(_OUT_OF_SCOPE)
                if rec.state != "CLOSED":
                    closed.append(await _close_managed_doc(db, op, rec, note, pools))
    return closed


async def reopen_doc(db: AsyncSession, op: User, rec: DocRecon, note: str | None = None) -> DocRecon:
    """关账复核员退回重对（待关账 → 待对账）或撤销单据关账（已关账 → 待对账，限未月度关账月份）。"""
    require_perm(op, "recon:close", msg="仅关账复核员可执行退回或撤销关账")
    await db.refresh(rec, with_for_update=True)
    await _require_managed(db, rec)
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
    await db.flush()
    pools = await _pools(db)
    info = await _compute_all(db, handler_doc_ids={rec.erp_doc_id})
    await _sync_tasks(db, [rec], info, pools)
    recipients = _effective_handlers(rec, info[rec.erp_doc_id], pools) or pools.keepers
    act = "撤销关账并退回重对" if was_closed else "退回重新对账"
    suffix = f"（{reason}）" if reason else ""
    for uid in sorted(recipients - {op.id}):
        await notify(db, uid, f"关账复核员 {op.name} 将单据 {rec.erp_doc_no} {act}{suffix}", "docrecon", rec.id)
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
                managed_records()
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

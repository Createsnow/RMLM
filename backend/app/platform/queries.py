"""跨业务域共用的纯只读基础查询（L1），用于消除平级服务模块之间的循环引用。"""
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, case, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ..db.models import DocAlloc, ErpDoc, ErpLine, Event, HistoryLine, LedgerLine, Material, ReqItem, Requisition, User
from .common import D, kv_get, kv_list, kv_set, period_of, qs

PERIOD_CLOSE_PREFIX = "period_close:"


def managed_recon_doc_ids() -> Select:
    """正式对账主单必须有真实申请和有效一级领用行，部分绑定也按整单纳入。

    审批及接单在配单时校验。已绑定后不能因金蝶撤审、作废或改量而漏掉异常。
    退库单随主单核对，历史快照自身不能证明单据仍然在管。
    """
    return (
        select(ErpLine.doc_id)
        .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
        .join(LedgerLine, LedgerLine.erp_line_id == ErpLine.id)
        .join(Requisition, Requisition.id == LedgerLine.requisition_id)
        .where(ErpDoc.doc_type.in_(("LL", "AB")), LedgerLine.level == 1, LedgerLine.voided.is_(False))
        .distinct()
    )


async def period_closed(db: AsyncSession, d: date | datetime) -> bool:
    """指定日期所属月份是否已在中台关账。"""
    pc = await kv_get(db, f"{PERIOD_CLOSE_PREFIX}{period_of(d)}")
    return bool(isinstance(pc, dict) and pc.get("closed"))


async def list_period_closes(db: AsyncSession) -> dict[str, dict]:
    """返回全部关账记录，映射为 {YYYY-MM: {"period", "closed", "closed_by", "closed_at"}}。"""
    return {k: v for k, v in (await kv_list(db, PERIOD_CLOSE_PREFIX)).items() if isinstance(v, dict)}


async def set_period_close(
    db: AsyncSession,
    period: str,
    *,
    closed: bool = True,
    closed_by: int | None = None,
    closed_at: datetime | None = None,
) -> dict:
    """写入或更新指定月份的中台关账状态（存储于 sys_setting key = period_close:YYYY-MM）。"""
    data = {
        "period": period,
        "closed": bool(closed),
        "closed_by": closed_by,
        "closed_at": closed_at.isoformat(sep=" ") if closed_at else None,
    }
    await kv_set(db, f"{PERIOD_CLOSE_PREFIX}{period}", data, updated_by=closed_by)
    return data


def issued_totals(rows: Iterable[tuple[int, int, Decimal, Decimal | None]]) -> dict[int, Decimal]:
    """同一出库行的多码领用量先合计，再与金蝶行量取大值。同步调减不能释放仍在台账的额度。"""
    by_line: dict[tuple[int, int], Decimal] = defaultdict(Decimal)
    erp_qty: dict[int, Decimal] = {}
    for item_id, line_id, qty, current in rows:
        by_line[item_id, line_id] += D(qty)
        erp_qty[line_id] = D(current)
    totals: dict[int, Decimal] = defaultdict(Decimal)
    for (item_id, line_id), qty in by_line.items():
        totals[item_id] += max(qty, erp_qty[line_id])
    return dict(totals)


async def issued_quantities(db: AsyncSession, item_ids: list[int], *, lock: bool = False) -> dict[int, Decimal]:
    if not item_ids:
        return {}
    stmt = (
        select(LedgerLine.req_item_id, LedgerLine.erp_line_id, LedgerLine.qty, ErpLine.qty)
        .outerjoin(ErpLine, ErpLine.id == LedgerLine.erp_line_id)
        .where(LedgerLine.req_item_id.in_(item_ids), LedgerLine.level == 1, LedgerLine.erp_line_id.is_not(None))
    )
    # 写入时申请已锁定，使用当前读避免重复读快照漏算刚提交的其他分批。
    if lock:
        stmt = stmt.with_for_update(read=True)
    return issued_totals((await db.execute(stmt)).tuples())


async def issued_qty(db: AsyncSession, item: ReqItem, *, lock: bool = False) -> Decimal:
    return (await issued_quantities(db, [item.id], lock=lock)).get(item.id, D(0))


def pending_issue_request_ids() -> Select:
    """待开队列与 issued_totals 保持相同的分录去重和占用量口径。"""
    bindings = (
        select(LedgerLine.req_item_id, LedgerLine.erp_line_id, func.sum(LedgerLine.qty).label("bound_qty"))
        .where(LedgerLine.level == 1, LedgerLine.erp_line_id.is_not(None))
        .group_by(LedgerLine.req_item_id, LedgerLine.erp_line_id)
        .subquery()
    )
    used = case((ErpLine.qty > bindings.c.bound_qty, ErpLine.qty), else_=bindings.c.bound_qty)
    return (
        select(ReqItem.req_id)
        .outerjoin(bindings, bindings.c.req_item_id == ReqItem.id)
        .outerjoin(ErpLine, ErpLine.id == bindings.c.erp_line_id)
        .group_by(ReqItem.req_id, ReqItem.id, ReqItem.qty)
        .having(func.round(func.coalesce(func.sum(used), 0), 3) < ReqItem.qty)
    )


async def req_issue_done(db: AsyncSession, req: Requisition) -> bool:
    """申请是否已完成开单（非审核通过状态，或每项物料绑定的金蝶单合计均已开够）。"""
    if req.status != "APPROVED":
        return True
    for it in req.items:
        if await issued_qty(db, it) < D(it.qty):
            return False
    return True


DICT_CHANGES_KEY = "dict_changes"


async def dict_changes_store(db: AsyncSession) -> dict:
    """读取数据字典变更申请存储（落库 sys_setting key = dict_changes）。"""
    raw = await kv_get(db, DICT_CHANGES_KEY)
    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        return {"seq": int(raw.get("seq") or 0), "items": list(raw["items"])}
    return {"seq": 0, "items": []}


# ------------------------------------------------------------------ 金蝶源单动态绑定查询
async def live_alloc_by_erp_line(db: AsyncSession, erp_line_ids: list[int]) -> dict[int, Decimal]:
    """按单据行汇总有效分摊数量（排除已生效冲销的退库/报废事件）。"""
    uniq = sorted({int(i) for i in erp_line_ids if i})
    if not uniq:
        return {}
    reversed_ids = set(
        (await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL", Event.status == "EFFECTIVE"))).all()
    )
    live = DocAlloc.event_id.not_in(reversed_ids) if reversed_ids else true()
    rows = (
        await db.execute(
            select(DocAlloc.erp_line_id, func.coalesce(func.sum(DocAlloc.qty), 0))
            .where(DocAlloc.erp_line_id.in_(uniq), live)
            .group_by(DocAlloc.erp_line_id)
        )
    ).all()
    return {int(lid): D(total) for lid, total in rows}


async def resolve_erp_line_sources(db: AsyncSession, lines: list[ErpLine]) -> dict[int, dict]:
    """动态解析退废单据行（TL / BF）与源领料单（LL / AB）、领用台账行及历史基线的绑定关系。

    返回 {erp_line.id: {...}}：
    - src_scope: "MANAGED"（源单在本地 erp_doc 中）/ "HISTORY"（有源单号但不在本地 erp_doc）/ "NONE"（无源单号）
    - in_history_baseline: 当 src_scope == "HISTORY" 时，源单号是否命中历史台账 history_line
    - src_doc_id / src_doc_no / src_erp_line_id / src_line_no: 精确命中的源单与源单行
    - ledger_lines: 关联的一级未作废领用行列表 [{id, code, holder_id, holder, issued_by}]
    """
    if not lines:
        return {}
    src_nos = sorted({(ln.src_bill_no or "").strip() for ln in lines if ln.src_bill_no and ln.src_bill_no.strip()})
    src_entry_ids = sorted({int(ln.src_entry_id) for ln in lines if ln.src_entry_id})

    src_docs_by_no: dict[str, ErpDoc] = {}
    src_docs_by_id: dict[int, ErpDoc] = {}
    if src_nos:
        for d in (await db.scalars(select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.no.in_(src_nos)))).all():
            src_docs_by_no[d.no] = d
            src_docs_by_id[d.id] = d

    conds = []
    if src_entry_ids:
        conds.append(ErpLine.erp_entry_id.in_(src_entry_ids))
    if src_docs_by_id:
        conds.append(ErpLine.doc_id.in_(list(src_docs_by_id)))

    src_lines_by_entry: dict[int, list[ErpLine]] = defaultdict(list)
    src_lines_by_doc_mat: dict[tuple[int, int], list[ErpLine]] = defaultdict(list)
    candidate_src_line_ids: set[int] = set()
    if conds:
        extra_doc_ids: set[int] = set()
        fetched_src_lines = list((await db.scalars(select(ErpLine).where(or_(*conds)).order_by(ErpLine.line_no, ErpLine.id))).all())
        for sl in fetched_src_lines:
            if sl.doc_id not in src_docs_by_id:
                extra_doc_ids.add(sl.doc_id)
        if extra_doc_ids:
            for d in (await db.scalars(select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.id.in_(list(extra_doc_ids))))).all():
                src_docs_by_id[d.id] = d
                src_docs_by_no.setdefault(d.no, d)
        for sl in fetched_src_lines:
            sdoc = src_docs_by_id.get(sl.doc_id)
            if not sdoc or sdoc.doc_type not in ("LL", "AB"):
                continue
            if sl.erp_entry_id:
                src_lines_by_entry[int(sl.erp_entry_id)].append(sl)
            src_lines_by_doc_mat[(sl.doc_id, sl.material_id)].append(sl)
            candidate_src_line_ids.add(sl.id)

    hist_check_nos = [
        no for no in src_nos
        if (no not in src_docs_by_no) or (src_docs_by_no[no].source == "API_REF")
    ]
    history_nos: set[str] = set()
    if hist_check_nos:
        history_nos = set(
            (await db.scalars(select(HistoryLine.doc_no).where(HistoryLine.doc_no.in_(hist_check_nos)).distinct())).all()
        )

    ledger_by_erp_line: dict[int, list[LedgerLine]] = defaultdict(list)
    holder_ids: set[int] = set()
    if candidate_src_line_ids:
        roots = list(
            (
                await db.scalars(
                    select(LedgerLine)
                    .options(noload(LedgerLine.events))
                    .where(
                        LedgerLine.erp_line_id.in_(list(candidate_src_line_ids)),
                        LedgerLine.level == 1,
                        LedgerLine.voided.is_(False),
                    )
                    .order_by(LedgerLine.id)
                )
            ).all()
        )
        for ll in roots:
            ledger_by_erp_line[int(ll.erp_line_id)].append(ll)
            holder_ids.add(ll.holder_id)
    user_names = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(list(holder_ids))))).all())
        if holder_ids else {}
    )

    out: dict[int, dict] = {}
    for ln in lines:
        s_no = (ln.src_bill_no or "").strip() or None
        s_type = (ln.src_bill_type or "").strip() or None
        s_entry = int(ln.src_entry_id) if ln.src_entry_id else None
        s_doc = src_docs_by_no.get(s_no) if s_no else None
        s_line: ErpLine | None = None

        if s_entry and s_entry in src_lines_by_entry:
            cands = src_lines_by_entry[s_entry]
            if s_doc is not None:
                same_doc = [c for c in cands if c.doc_id == s_doc.id]
                s_line = same_doc[0] if same_doc else cands[0]
            else:
                s_line = cands[0]
                s_doc = src_docs_by_id.get(s_line.doc_id)

        matched_erp_line_ids: list[int] = []
        if s_line is not None:
            matched_erp_line_ids = [s_line.id]
        elif s_doc is not None:
            mat_lines = src_lines_by_doc_mat.get((s_doc.id, ln.material_id), [])
            if len(mat_lines) == 1:
                s_line = mat_lines[0]
            matched_erp_line_ids = [c.id for c in mat_lines]

        ledgers: list[dict] = []
        seen_lid: set[int] = set()
        for elid in matched_erp_line_ids:
            for ll in ledger_by_erp_line.get(elid, []):
                if ll.id in seen_lid:
                    continue
                seen_lid.add(ll.id)
                ledgers.append({
                    "id": ll.id,
                    "code": ll.code,
                    "holder_id": ll.holder_id,
                    "holder": user_names.get(ll.holder_id),
                    "issued_by": ll.issued_by,
                })

        if not s_no and s_doc is None:
            scope = "NONE"
        elif s_doc is not None and (s_doc.source != "API_REF" or bool(ledgers)):
            scope = "MANAGED"
        else:
            scope = "HISTORY"

        resolved_no = s_doc.no if s_doc else s_no
        out[ln.id] = {
            "src_bill_type": s_type,
            "src_bill_no": s_no or (s_doc.no if s_doc else None),
            "src_entry_id": s_entry,
            "src_scope": scope,
            "src_doc_synced": s_doc is not None,
            "src_doc_source": s_doc.source if s_doc else None,
            "in_history_baseline": bool(scope == "HISTORY" and resolved_no and resolved_no in history_nos),
            "src_doc_id": s_doc.id if s_doc else None,
            "src_doc_no": resolved_no,
            "src_erp_line_id": s_line.id if s_line else None,
            "src_line_no": s_line.line_no if s_line else None,
            "ledger_lines": ledgers,
        }
    return out


async def doc_source_scopes(
    db: AsyncSession,
    docs: list[ErpDoc],
    lines_map: dict[int, list[ErpLine]] | None = None,
    alloc_by_line: dict[int, Decimal] | None = None,
) -> dict[int, dict]:
    """按单据汇总动态源单归属范围（MANAGED / HISTORY / MIXED / NONE）。
    - 对超窗口按单补拉的 LL / AB（source='API_REF'）：尚未绑定任何未作废一级领用行时 history_source_only=True，
      一旦绑定领用行或晋升为 source='API' 则动态转为在管；
    - 对 TL / BF：全部非零明细行均指向未纳管或未绑定的 API_REF 历史源单且尚无有效分摊时 history_source_only=True
      （保留镜像与双向追溯，不产生虚假新台账对账差异、不阻断月末关账）。"""
    if not docs:
        return {}
    dispose_docs = [d for d in docs if d.doc_type == "TL"]
    ref_ll_ids = [d.id for d in docs if d.doc_type in ("LL", "AB") and d.source == "API_REF"]
    bound_ref_ll_ids: set[int] = set()
    if ref_ll_ids:
        bound_ref_ll_ids = set(
            (
                await db.scalars(
                    select(ErpLine.doc_id)
                    .join(LedgerLine, LedgerLine.erp_line_id == ErpLine.id)
                    .where(
                        ErpLine.doc_id.in_(ref_ll_ids),
                        LedgerLine.level == 1,
                        LedgerLine.voided.is_(False),
                    )
                    .distinct()
                )
            ).all()
        )
    if lines_map is None:
        lines_map = defaultdict(list)
        if dispose_docs:
            dids = [d.id for d in dispose_docs]
            for ln in (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_(dids)).order_by(ErpLine.line_no, ErpLine.id))).all():
                lines_map[ln.doc_id].append(ln)

    dispose_lines = [ln for d in dispose_docs for ln in lines_map.get(d.id, [])]
    line_sources = await resolve_erp_line_sources(db, dispose_lines) if dispose_lines else {}
    if alloc_by_line is None:
        alloc_by_line = await live_alloc_by_erp_line(db, [ln.id for ln in dispose_lines]) if dispose_lines else {}

    out: dict[int, dict] = {}
    for d in docs:
        if d.doc_type != "TL":
            if d.doc_type in ("LL", "AB") and d.source == "API_REF":
                is_bound = d.id in bound_ref_ll_ids
                out[d.id] = {
                    "src_scope": "MANAGED" if is_bound else "HISTORY",
                    "history_source_only": not is_bound,
                    "src_bill_nos": [],
                    "src_doc_synced": True,
                    "in_history_baseline": False,
                    "line_sources": {},
                }
            else:
                out[d.id] = {
                    "src_scope": "NONE",
                    "history_source_only": False,
                    "src_bill_nos": [],
                    "src_doc_synced": False,
                    "in_history_baseline": False,
                    "line_sources": {},
                }
            continue
        d_lines = lines_map.get(d.id, [])
        d_line_sources = {ln.id: line_sources[ln.id] for ln in d_lines if ln.id in line_sources}
        src_bill_nos = sorted({
            info["src_bill_no"] for info in d_line_sources.values() if info.get("src_bill_no")
        })
        src_doc_synced = any(info.get("src_doc_synced") for info in d_line_sources.values())
        in_hist_base = any(info.get("in_history_baseline") for info in d_line_sources.values())
        active_lines = [ln for ln in d_lines if D(ln.qty) != 0]
        scopes = {d_line_sources[ln.id]["src_scope"] for ln in active_lines if ln.id in d_line_sources}
        has_alloc = any(D(alloc_by_line.get(ln.id, 0)) > 0 for ln in d_lines)

        if not scopes or scopes == {"NONE"}:
            scope = "NONE"
            hist_only = False
        elif scopes == {"HISTORY"} and not has_alloc:
            scope = "HISTORY"
            hist_only = True
        elif scopes == {"MANAGED"}:
            scope = "MANAGED"
            hist_only = False
        elif "HISTORY" in scopes and ("MANAGED" in scopes or "NONE" in scopes):
            scope = "MIXED"
            hist_only = False
        else:
            # 全部为 HISTORY 但已发生手工分摊：转按在管单据参与对账
            scope = "MANAGED" if has_alloc else "NONE"
            hist_only = False

        out[d.id] = {
            "src_scope": scope,
            "history_source_only": hist_only,
            "src_bill_nos": src_bill_nos,
            "src_doc_synced": src_doc_synced,
            "in_history_baseline": in_hist_base,
            "line_sources": d_line_sources,
        }
    return out


async def downstream_docs_by_ll_lines(
    db: AsyncSession,
    ll_lines: list[ErpLine],
    ll_docs_by_id: dict[int, ErpDoc],
) -> dict[int, list[dict]]:
    """反向查找关联到领料单行（LL / AB）的全部金蝶退废单据明细（TL / BF）。"""
    if not ll_lines:
        return {}
    entry_ids = sorted({int(ln.erp_entry_id) for ln in ll_lines if ln.erp_entry_id})
    doc_nos = sorted({ll_docs_by_id[ln.doc_id].no for ln in ll_lines if ln.doc_id in ll_docs_by_id})
    conds = []
    if entry_ids:
        conds.append(ErpLine.src_entry_id.in_(entry_ids))
    if doc_nos:
        conds.append(ErpLine.src_bill_no.in_(doc_nos))
    if not conds:
        return {}

    rows = (
        await db.execute(
            select(ErpLine, ErpDoc)
            .options(noload(ErpDoc.lines))
            .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
            .where(ErpDoc.doc_type == "TL", ErpLine.qty > 0, or_(*conds))
            .order_by(ErpDoc.doc_date.desc(), ErpDoc.id.desc(), ErpLine.line_no)
        )
    ).all()
    if not rows:
        return {}

    alloc_map = await live_alloc_by_erp_line(db, [ln.id for ln, _ in rows])
    by_src_entry: dict[int, list[tuple[ErpLine, ErpDoc]]] = defaultdict(list)
    by_src_no_mat: dict[tuple[str, int], list[tuple[ErpLine, ErpDoc]]] = defaultdict(list)
    for dln, ddoc in rows:
        if dln.src_entry_id:
            by_src_entry[int(dln.src_entry_id)].append((dln, ddoc))
        if dln.src_bill_no:
            by_src_no_mat[(dln.src_bill_no, dln.material_id)].append((dln, ddoc))

    out: dict[int, list[dict]] = {}
    for ll_ln in ll_lines:
        ll_doc = ll_docs_by_id.get(ll_ln.doc_id)
        matched: list[tuple[ErpLine, ErpDoc]] = []
        seen_ids: set[int] = set()
        if ll_ln.erp_entry_id:
            for dln, ddoc in by_src_entry.get(int(ll_ln.erp_entry_id), []):
                if dln.id not in seen_ids:
                    seen_ids.add(dln.id)
                    matched.append((dln, ddoc))
        if ll_doc is not None:
            for dln, ddoc in by_src_no_mat.get((ll_doc.no, ll_ln.material_id), []):
                if dln.id in seen_ids:
                    continue
                # 若双方都有明确的分录内码且不相等，说明指向的是同单同物料的另一行，不误配
                if dln.src_entry_id and ll_ln.erp_entry_id and int(dln.src_entry_id) != int(ll_ln.erp_entry_id):
                    continue
                seen_ids.add(dln.id)
                matched.append((dln, ddoc))
        if not matched:
            continue
        items = []
        for dln, ddoc in matched:
            alloc = D(alloc_map.get(dln.id, 0))
            unalloc = max(D(0), D(dln.qty) - alloc)
            items.append({
                "doc_id": ddoc.id,
                "doc_no": ddoc.no,
                "doc_type": ddoc.doc_type,
                "erp_bill_type": ddoc.erp_bill_type,
                "doc_date": ddoc.doc_date.isoformat() if ddoc.doc_date else None,
                "erp_doc_status": ddoc.erp_doc_status,
                "erp_cancel_status": ddoc.erp_cancel_status,
                "erp_approved": ddoc.erp_approved,
                "line_no": dln.line_no,
                "erp_line_id": dln.id,
                "qty": qs(D(dln.qty)),
                "allocated_qty": qs(alloc),
                "unallocated_qty": qs(unalloc),
            })
        out[ll_ln.id] = items
    return out


async def downstream_docs_by_history_nos(
    db: AsyncSession,
    doc_nos: list[str],
) -> dict[tuple[str, str], list[dict]]:
    """为历史基线行按（原领料单号, 物料编码）查找已同步进来的后续金蝶退废单据。"""
    uniq = sorted({(n or "").strip() for n in doc_nos if n and n.strip()})
    if not uniq:
        return {}
    rows = (
        await db.execute(
            select(ErpLine, ErpDoc, Material.code)
            .options(noload(ErpDoc.lines))
            .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
            .join(Material, Material.id == ErpLine.material_id)
            .where(ErpDoc.doc_type == "TL", ErpLine.qty > 0, ErpLine.src_bill_no.in_(uniq))
            .order_by(ErpDoc.doc_date.desc(), ErpDoc.id.desc(), ErpLine.line_no)
        )
    ).all()
    out: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for dln, ddoc, mcode in rows:
        out[(dln.src_bill_no, mcode)].append({
            "doc_id": ddoc.id,
            "doc_no": ddoc.no,
            "doc_type": ddoc.doc_type,
            "erp_bill_type": ddoc.erp_bill_type,
            "doc_date": ddoc.doc_date.isoformat() if ddoc.doc_date else None,
            "erp_approved": ddoc.erp_approved,
            "line_no": dln.line_no,
            "qty": qs(D(dln.qty)),
        })
    return dict(out)

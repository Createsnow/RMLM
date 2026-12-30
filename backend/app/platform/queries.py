"""跨业务域共用的纯只读基础查询（L1），用于消除平级服务模块之间的循环引用。"""
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, and_, case, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, noload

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
def _chunks(items: list, size: int = 500):
    for i in range(0, len(items), size):
        yield items[i:i + size]


async def effective_reversed_event_ids(db: AsyncSession) -> set[int]:
    """查询全部已生效冲销所指向的原事件 ID 集合（单次查出供同请求内复用）。"""
    return {
        int(rid)
        for rid in (
            await db.scalars(
                select(Event.reverses_id).where(
                    Event.etype == "REVERSAL",
                    Event.status == "EFFECTIVE",
                    Event.reverses_id.is_not(None),
                )
            )
        ).all()
    }


async def live_alloc_by_erp_line(
    db: AsyncSession,
    erp_line_ids: list[int],
    *,
    reversed_ids: set[int] | None = None,
) -> dict[int, Decimal]:
    """按单据行汇总有效分摊数量（排除已生效冲销的退库/报废事件）。"""
    uniq = sorted({int(i) for i in erp_line_ids if i})
    if not uniq:
        return {}
    if reversed_ids is None:
        reversed_ids = await effective_reversed_event_ids(db)
    live = DocAlloc.event_id.not_in(reversed_ids) if reversed_ids else true()
    out: dict[int, Decimal] = {}
    for batch in _chunks(uniq):
        rows = (
            await db.execute(
                select(DocAlloc.erp_line_id, func.coalesce(func.sum(DocAlloc.qty), 0))
                .where(DocAlloc.erp_line_id.in_(batch), live)
                .group_by(DocAlloc.erp_line_id)
            )
        ).all()
        for lid, total in rows:
            out[int(lid)] = D(total)
    return out


async def resolve_erp_line_sources(
    db: AsyncSession,
    lines: list[ErpLine],
    *,
    include_ledgers: bool = True,
    include_history_baseline: bool = True,
) -> dict[int, dict]:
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

    # 标量列读取源单头（id, no, doc_type, source），避免加载完整 ORM 对象。
    src_docs_by_no: dict[str, tuple[int, str, str, str]] = {}
    src_docs_by_id: dict[int, tuple[int, str, str, str]] = {}
    if src_nos:
        for batch in _chunks(src_nos):
            for did, no, dtype, source in (
                await db.execute(
                    select(ErpDoc.id, ErpDoc.no, ErpDoc.doc_type, ErpDoc.source).where(ErpDoc.no.in_(batch))
                )
            ).all():
                rec = (int(did), str(no), str(dtype), str(source))
                src_docs_by_no[rec[1]] = rec
                src_docs_by_id[rec[0]] = rec

    # 拆分跨列 OR 查询为两步精准索引查询：
    # 1) 优先按 erp_entry_id 查分录（走 ix_erp_line_erp_entry_id）；
    # 2) 仅对未命中 src_entry_id 但命中 src_docs_by_no 的单据，再按 doc_id 兜底查询（走 ux_erp_line_doc_line）。
    src_lines_by_entry: dict[int, list[tuple[int, int, int, int, int | None]]] = defaultdict(list)
    src_lines_by_doc_mat: dict[tuple[int, int], list[tuple[int, int, int, int, int | None]]] = defaultdict(list)
    candidate_src_line_doc: dict[int, int] = {}

    if src_entry_ids:
        entry_rows: list[tuple[int, int, int, int, int | None]] = []
        for batch in _chunks(src_entry_ids):
            for lid, doc_id, line_no, mat_id, entry_id in (
                await db.execute(
                    select(ErpLine.id, ErpLine.doc_id, ErpLine.line_no, ErpLine.material_id, ErpLine.erp_entry_id)
                    .where(ErpLine.erp_entry_id.in_(batch))
                )
            ).all():
                entry_rows.append((int(lid), int(doc_id), int(line_no), int(mat_id), int(entry_id) if entry_id else None))
        entry_rows.sort(key=lambda r: (r[2], r[0]))
        extra_doc_ids = sorted({r[1] for r in entry_rows if r[1] not in src_docs_by_id})
        if extra_doc_ids:
            for batch in _chunks(extra_doc_ids):
                for did, no, dtype, source in (
                    await db.execute(
                        select(ErpDoc.id, ErpDoc.no, ErpDoc.doc_type, ErpDoc.source).where(ErpDoc.id.in_(batch))
                    )
                ).all():
                    rec = (int(did), str(no), str(dtype), str(source))
                    src_docs_by_id[rec[0]] = rec
                    src_docs_by_no.setdefault(rec[1], rec)
        for sl in entry_rows:
            sdoc = src_docs_by_id.get(sl[1])
            if not sdoc or sdoc[2] not in ("LL", "AB"):
                continue
            if sl[4]:
                src_lines_by_entry[sl[4]].append(sl)
            src_lines_by_doc_mat[(sl[1], sl[3])].append(sl)
            candidate_src_line_doc[sl[0]] = sl[1]

    fallback_doc_ids = sorted({
        src_docs_by_no[s_no][0]
        for ln in lines
        for s_no in ((ln.src_bill_no or "").strip(),)
        if s_no
        and s_no in src_docs_by_no
        and src_docs_by_no[s_no][2] in ("LL", "AB")
        and not (ln.src_entry_id and int(ln.src_entry_id) in src_lines_by_entry)
    })
    if fallback_doc_ids:
        doc_rows: list[tuple[int, int, int, int, int | None]] = []
        for batch in _chunks(fallback_doc_ids):
            for lid, doc_id, line_no, mat_id, entry_id in (
                await db.execute(
                    select(ErpLine.id, ErpLine.doc_id, ErpLine.line_no, ErpLine.material_id, ErpLine.erp_entry_id)
                    .where(ErpLine.doc_id.in_(batch))
                )
            ).all():
                doc_rows.append((int(lid), int(doc_id), int(line_no), int(mat_id), int(entry_id) if entry_id else None))
        doc_rows.sort(key=lambda r: (r[2], r[0]))
        seen_in_doc_mat: set[int] = set(candidate_src_line_doc)
        for sl in doc_rows:
            if sl[0] not in seen_in_doc_mat:
                src_lines_by_doc_mat[(sl[1], sl[3])].append(sl)
                candidate_src_line_doc[sl[0]] = sl[1]
                seen_in_doc_mat.add(sl[0])
        for key in src_lines_by_doc_mat:
            if len(src_lines_by_doc_mat[key]) > 1:
                src_lines_by_doc_mat[key].sort(key=lambda r: (r[2], r[0]))

    history_nos: set[str] = set()
    if include_history_baseline:
        hist_check_nos = [
            no for no in src_nos
            if (no not in src_docs_by_no) or (src_docs_by_no[no][3] == "API_REF")
        ]
        if hist_check_nos:
            for batch in _chunks(hist_check_nos):
                history_nos.update(
                    (await db.scalars(select(HistoryLine.doc_no).where(HistoryLine.doc_no.in_(batch)).distinct())).all()
                )

    ledger_by_erp_line: dict[int, list[tuple[int, str, int, int | None]]] = defaultdict(list)
    bound_api_ref_lines: set[int] = set()
    user_names: dict[int, str] = {}
    if include_ledgers:
        cand_ids = sorted(candidate_src_line_doc)
        if cand_ids:
            holder_ids: set[int] = set()
            roots: list[tuple[int, int, str, int, int | None]] = []
            for batch in _chunks(cand_ids):
                for lid, elid, code, holder_id, issued_by in (
                    await db.execute(
                        select(
                            LedgerLine.id,
                            LedgerLine.erp_line_id,
                            LedgerLine.code,
                            LedgerLine.holder_id,
                            LedgerLine.issued_by,
                        ).where(
                            LedgerLine.erp_line_id.in_(batch),
                            LedgerLine.level == 1,
                            LedgerLine.voided.is_(False),
                        )
                    )
                ).all():
                    if elid is not None:
                        roots.append((int(lid), int(elid), str(code), int(holder_id), int(issued_by) if issued_by else None))
                        holder_ids.add(int(holder_id))
            roots.sort(key=lambda r: r[0])
            for lid, elid, code, holder_id, issued_by in roots:
                ledger_by_erp_line[elid].append((lid, code, holder_id, issued_by))
            if holder_ids:
                for batch in _chunks(sorted(holder_ids)):
                    user_names.update(
                        (await db.execute(select(User.id, User.name).where(User.id.in_(batch)))).all()
                    )
    else:
        # 轻量模式无需返回 src_ledger_lines，但仍须检查 API_REF 源单行是否已绑定，以保持 MANAGED/HISTORY 判定严格一致。
        api_ref_line_ids = sorted({
            sl_id for sl_id, sl_doc_id in candidate_src_line_doc.items()
            if src_docs_by_id.get(sl_doc_id) and src_docs_by_id[sl_doc_id][3] == "API_REF"
        })
        if api_ref_line_ids:
            for batch in _chunks(api_ref_line_ids):
                bound_api_ref_lines.update(
                    int(elid)
                    for elid in (
                        await db.scalars(
                            select(LedgerLine.erp_line_id)
                            .where(
                                LedgerLine.erp_line_id.in_(batch),
                                LedgerLine.level == 1,
                                LedgerLine.voided.is_(False),
                            )
                            .distinct()
                        )
                    ).all()
                    if elid is not None
                )

    out: dict[int, dict] = {}
    for ln in lines:
        s_no = (ln.src_bill_no or "").strip() or None
        s_type = (ln.src_bill_type or "").strip() or None
        s_entry = int(ln.src_entry_id) if ln.src_entry_id else None
        s_doc = src_docs_by_no.get(s_no) if s_no else None
        s_line: tuple[int, int, int, int, int | None] | None = None

        if s_entry and s_entry in src_lines_by_entry:
            cands = src_lines_by_entry[s_entry]
            if s_doc is not None:
                same_doc = [c for c in cands if c[1] == s_doc[0]]
                s_line = same_doc[0] if same_doc else cands[0]
            else:
                s_line = cands[0]
                s_doc = src_docs_by_id.get(s_line[1])

        matched_erp_line_ids: list[int] = []
        if s_line is not None:
            matched_erp_line_ids = [s_line[0]]
        elif s_doc is not None:
            mat_lines = src_lines_by_doc_mat.get((s_doc[0], ln.material_id), [])
            if len(mat_lines) == 1:
                s_line = mat_lines[0]
            matched_erp_line_ids = [c[0] for c in mat_lines]

        ledgers: list[dict] = []
        has_bound_ledger = False
        if include_ledgers:
            seen_lid: set[int] = set()
            for elid in matched_erp_line_ids:
                for lid, code, holder_id, issued_by in ledger_by_erp_line.get(elid, []):
                    if lid in seen_lid:
                        continue
                    seen_lid.add(lid)
                    ledgers.append({
                        "id": lid,
                        "code": code,
                        "holder_id": holder_id,
                        "holder": user_names.get(holder_id),
                        "issued_by": issued_by,
                    })
            has_bound_ledger = bool(ledgers)
        else:
            has_bound_ledger = any(elid in bound_api_ref_lines for elid in matched_erp_line_ids)

        if not s_no and s_doc is None:
            scope = "NONE"
        elif s_doc is not None and (s_doc[3] != "API_REF" or has_bound_ledger):
            scope = "MANAGED"
        else:
            scope = "HISTORY"

        resolved_no = s_doc[1] if s_doc else s_no
        out[ln.id] = {
            "src_bill_type": s_type,
            "src_bill_no": s_no or (s_doc[1] if s_doc else None),
            "src_entry_id": s_entry,
            "src_scope": scope,
            "src_doc_synced": s_doc is not None,
            "src_doc_source": s_doc[3] if s_doc else None,
            "in_history_baseline": bool(scope == "HISTORY" and resolved_no and resolved_no in history_nos),
            "src_doc_id": s_doc[0] if s_doc else None,
            "src_doc_no": resolved_no,
            "src_erp_line_id": s_line[0] if s_line else None,
            "src_line_no": s_line[2] if s_line else None,
            "ledger_lines": ledgers,
        }
    return out


async def _requisition_linked_return_ids(
    db: AsyncSession,
    lines: Iterable[ErpLine],
    alloc_by_line: dict[int, Decimal],
    reversed_ids: set[int] | None,
) -> set[int]:
    """按对账的关联规则找出退库单。源单号、源分录、有效分摊任一路径命中即纳入整单。"""
    by_no: dict[str, set[int]] = defaultdict(set)
    by_entry: dict[int, set[int]] = defaultdict(set)
    allocated: dict[int, int] = {}
    for ln in lines:
        if ln.qty > 0:
            no = (ln.src_bill_no or "").strip()
            if no:
                by_no[no].add(ln.doc_id)
            if ln.src_entry_id:
                by_entry[ln.src_entry_id].add(ln.doc_id)
        if alloc_by_line.get(ln.id, 0) > 0:
            allocated[ln.id] = ln.doc_id

    linked: set[int] = set()
    managed = managed_recon_doc_ids()
    roots = managed.add_columns(ErpLine.id.label("line_id"), LedgerLine.id.label("root_id")).subquery()
    for batch in _chunks(list(by_no)):
        stmt = select(ErpDoc.no).where(ErpDoc.no.in_(batch), ErpDoc.id.in_(managed))
        for no in await db.scalars(stmt):
            linked.update(by_no[no])

    # 部分配单也纳入整张出库单。金蝶已置零的分录仅在仍有有效绑定时保留。
    for batch in _chunks(list(by_entry)):
        stmt = select(ErpLine.erp_entry_id).where(
            ErpLine.erp_entry_id.in_(batch),
            ErpLine.doc_id.in_(managed),
            or_(ErpLine.qty > 0, ErpLine.id.in_(select(roots.c.line_id))),
        )
        for entry_id in await db.scalars(stmt):
            linked.update(by_entry[entry_id])

    # 无源或跨单核销时，沿退库事件追溯拆分行所属的一级领用行。
    if allocated and reversed_ids is None:
        reversed_ids = await effective_reversed_event_ids(db)
    for batch in _chunks(list(allocated)):
        stmt = (
            select(DocAlloc.erp_line_id)
            .join(Event, Event.id == DocAlloc.event_id)
            .join(LedgerLine, LedgerLine.id == Event.line_id)
            .join(Requisition, Requisition.id == LedgerLine.requisition_id)
            .where(
                DocAlloc.erp_line_id.in_(batch),
                Event.status == "EFFECTIVE",
                Event.id.not_in(reversed_ids) if reversed_ids else true(),
                or_(Event.etype == "RETURN", and_(Event.etype == "SCRAP", Event.scrap_mode == "WHOLE")),
                LedgerLine.voided.is_(False),
                func.coalesce(LedgerLine.root_id, LedgerLine.id).in_(select(roots.c.root_id)),
            )
        )
        for line_id in await db.scalars(stmt):
            linked.add(allocated[line_id])
    return linked


async def doc_source_scopes(
    db: AsyncSession,
    docs: list[ErpDoc],
    lines_map: dict[int, list[ErpLine]] | None = None,
    alloc_by_line: dict[int, Decimal] | None = None,
    *,
    include_ledgers: bool = True,
    include_history_baseline: bool = True,
    include_requisition_links: bool = False,
    reversed_ids: set[int] | None = None,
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
        for batch in _chunks(ref_ll_ids):
            bound_ref_ll_ids.update(
                (
                    await db.scalars(
                        select(ErpLine.doc_id)
                        .join(LedgerLine, LedgerLine.erp_line_id == ErpLine.id)
                        .where(
                            ErpLine.doc_id.in_(batch),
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
            for batch in _chunks(dids):
                for ln in (
                    await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_(batch)).order_by(ErpLine.line_no, ErpLine.id))
                ).all():
                    lines_map[ln.doc_id].append(ln)

    dispose_lines = [ln for d in dispose_docs for ln in lines_map.get(d.id, [])]
    line_sources = (
        await resolve_erp_line_sources(
            db,
            dispose_lines,
            include_ledgers=include_ledgers,
            include_history_baseline=include_history_baseline,
        )
        if dispose_lines else {}
    )
    if alloc_by_line is None:
        alloc_by_line = (
            await live_alloc_by_erp_line(db, [ln.id for ln in dispose_lines], reversed_ids=reversed_ids)
            if dispose_lines else {}
        )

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
    if include_requisition_links and dispose_docs:
        # 金蝶源单已同步不代表已绑定申请。保留原来源分类和人工核销候选，单独标记待收范围。
        linked = await _requisition_linked_return_ids(
            db, (ln for ln in dispose_lines if not out[ln.doc_id]["history_source_only"]),
            alloc_by_line, reversed_ids,
        )
        for d in dispose_docs:
            out[d.id]["linked_to_requisition"] = d.id in linked
    return out


async def tl_non_history_doc_ids(
    db: AsyncSession,
    *,
    reversed_ids: set[int] | None = None,
) -> set[int]:
    """精确查出全部非纯历史源单（history_source_only=False）的 TL 退库单 ID 集合。

    口径与 doc_source_scopes 严格等价，用于在分页前直接排除海量纯历史源单（或仅分页查询历史源单），
    避免全量加载历史退库单 ORM 对象与关联表。
    """
    if reversed_ids is None:
        reversed_ids = await effective_reversed_event_ids(db)
    live_cond = DocAlloc.event_id.not_in(reversed_ids) if reversed_ids else true()
    SrcDoc = aliased(ErpDoc)
    SrcLine = aliased(ErpLine)

    non_hist: set[int] = set()

    # 1. 已有有效分摊的 TL 单据（必定非纯历史）
    non_hist.update(
        int(did)
        for did in (
            await db.scalars(
                select(ErpLine.doc_id)
                .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                .join(DocAlloc, DocAlloc.erp_line_id == ErpLine.id)
                .where(ErpDoc.doc_type == "TL", DocAlloc.qty > 0, live_cond)
                .distinct()
            )
        ).all()
    )

    # 2. 存在非零明细按源单号命中非 API_REF 源单
    non_hist.update(
        int(did)
        for did in (
            await db.scalars(
                select(ErpLine.doc_id)
                .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                .join(SrcDoc, SrcDoc.no == func.trim(ErpLine.src_bill_no))
                .where(ErpDoc.doc_type == "TL", ErpLine.qty != 0, SrcDoc.source != "API_REF")
                .distinct()
            )
        ).all()
    )

    # 3. 存在非零明细无有效源单号（或未按号命中但按分录内码命中非 API_REF 出库单）
    #    注意：仅当 src_bill_no 为空且未按分录内码命中 API_REF 时才是 NONE；若命中 API_REF 交由步骤 5 精确复核。
    non_hist.update(
        int(did)
        for did in (
            await db.scalars(
                select(ErpLine.doc_id)
                .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                .join(SrcLine, SrcLine.erp_entry_id == ErpLine.src_entry_id)
                .join(SrcDoc, SrcDoc.id == SrcLine.doc_id)
                .where(
                    ErpDoc.doc_type == "TL",
                    ErpLine.qty != 0,
                    ErpLine.src_entry_id.is_not(None),
                    SrcDoc.doc_type.in_(("LL", "AB")),
                    SrcDoc.source != "API_REF",
                )
                .distinct()
            )
        ).all()
    )

    # 无源单号的活跃行：先排除那些按 src_entry_id 指向 API_REF 出库单的极少数边界行（交步骤 5 精确复核）
    points_to_api_ref_entry = (
        select(SrcLine.id)
        .join(SrcDoc, SrcDoc.id == SrcLine.doc_id)
        .where(
            SrcLine.erp_entry_id == ErpLine.src_entry_id,
            SrcDoc.doc_type.in_(("LL", "AB")),
            SrcDoc.source == "API_REF",
        )
        .exists()
    )
    non_hist.update(
        int(did)
        for did in (
            await db.scalars(
                select(ErpLine.doc_id)
                .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                .where(
                    ErpDoc.doc_type == "TL",
                    ErpLine.qty != 0,
                    or_(ErpLine.src_bill_no.is_(None), func.trim(ErpLine.src_bill_no) == ""),
                    or_(ErpLine.src_entry_id.is_(None), ~points_to_api_ref_entry),
                )
                .distinct()
            )
        ).all()
    )

    # 4. 全部明细行数量均为 0（或无明细行）的 TL 单据：无活跃行，history_source_only=False
    has_active_line = select(ErpLine.id).where(ErpLine.doc_id == ErpDoc.id, ErpLine.qty != 0).exists()
    non_hist.update(
        int(did)
        for did in (
            await db.scalars(select(ErpDoc.id).where(ErpDoc.doc_type == "TL", ~has_active_line))
        ).all()
    )

    # 5. 边界复核：命中已绑定一级台账的 API_REF 源单的 TL 单据（极少数，逐单交 doc_source_scopes 精确判定）
    api_ref_tl_ids: set[int] = set()
    api_ref_tl_ids.update(
        int(did)
        for did in (
            await db.scalars(
                select(ErpLine.doc_id)
                .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                .join(SrcDoc, SrcDoc.no == func.trim(ErpLine.src_bill_no))
                .where(ErpDoc.doc_type == "TL", ErpLine.qty != 0, SrcDoc.source == "API_REF")
                .distinct()
            )
        ).all()
    )
    api_ref_tl_ids.update(
        int(did)
        for did in (
            await db.scalars(
                select(ErpLine.doc_id)
                .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                .join(SrcLine, SrcLine.erp_entry_id == ErpLine.src_entry_id)
                .join(SrcDoc, SrcDoc.id == SrcLine.doc_id)
                .where(
                    ErpDoc.doc_type == "TL",
                    ErpLine.qty != 0,
                    ErpLine.src_entry_id.is_not(None),
                    SrcDoc.doc_type.in_(("LL", "AB")),
                    SrcDoc.source == "API_REF",
                )
                .distinct()
            )
        ).all()
    )
    api_ref_tl_ids -= non_hist
    if api_ref_tl_ids:
        ref_docs = list(
            (
                await db.scalars(
                    select(ErpDoc).options(noload(ErpDoc.lines)).where(ErpDoc.id.in_(sorted(api_ref_tl_ids)))
                )
            ).all()
        )
        if ref_docs:
            ref_scopes = await doc_source_scopes(
                db,
                ref_docs,
                include_ledgers=False,
                include_history_baseline=False,
                reversed_ids=reversed_ids,
            )
            for did, sc in ref_scopes.items():
                if not sc["history_source_only"]:
                    non_hist.add(did)

    return non_hist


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

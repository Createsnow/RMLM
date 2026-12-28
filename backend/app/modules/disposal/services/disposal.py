"""退库核销（多对多分摊）：良品退库与报废退库统一核销退库单（其他入库单 TL）。"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete as sql_delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core.errors import BizError
from ....db.models import DocAlloc, ErpDoc, ErpLine, Event, LedgerLine, User
from ....platform.common import D, close_todos, qs
from ....platform.policies import require_perm
from ....platform.queries import effective_reversed_event_ids
from ...recon import api as recon_api


async def delete_allocs_by_events(db: AsyncSession, event_ids: list[int]) -> int:
    """删除指定退库/报废事件关联的全部退库分摊记录（供管理员级联删行/删申请时释放退库单余量）。"""
    ids = list(dict.fromkeys(int(i) for i in event_ids if i is not None))
    if not ids:
        return 0
    res = await db.execute(sql_delete(DocAlloc).where(DocAlloc.event_id.in_(ids)))
    await db.flush()
    return int(res.rowcount or 0)


async def _reversed_ids(db: AsyncSession) -> set[int]:
    return await effective_reversed_event_ids(db)


async def _allocated(db: AsyncSession, *, erp_line_id: int | None = None, event_id: int | None = None) -> Decimal:
    q = select(func.coalesce(func.sum(DocAlloc.qty), 0))
    if erp_line_id:
        # 单据行已摊数量不算被冲销的事件：冲销后这部分单据数量空出来，可重新分摊给正确的事件
        q = q.where(DocAlloc.erp_line_id == erp_line_id)
        rev = await _reversed_ids(db)
        if rev:
            q = q.where(DocAlloc.event_id.not_in(rev))
    else:
        q = q.where(DocAlloc.event_id == event_id)
    return D(await db.scalar(q))


async def pending_events(
    db: AsyncSession,
    etype: str | None = None,
    *,
    reversed_ids: set[int] | None = None,
) -> list[dict]:
    """返回尚未摊满退库单（其他入库单）的退库事件（良品退库 + 报废退库）。

    在 SQL 层直接通过 LEFT JOIN 聚合 doc_alloc 排除已核销完毕的历史事件，避免全量加载历史 ORM 对象。
    """
    if reversed_ids is None:
        reversed_ids = await _reversed_ids(db)
    types = (etype,) if etype else ("RETURN", "SCRAP")
    alloc_subq = (
        select(
            DocAlloc.event_id.label("event_id"),
            func.round(func.sum(DocAlloc.qty), 3).label("alloc_qty"),
        )
        .group_by(DocAlloc.event_id)
        .subquery()
    )
    alloc_expr = func.coalesce(alloc_subq.c.alloc_qty, 0)
    stmt = (
        select(Event, alloc_expr.label("alloc_qty"))
        .outerjoin(alloc_subq, alloc_subq.c.event_id == Event.id)
        .where(
            Event.etype.in_(types),
            Event.status == "EFFECTIVE",
            or_(Event.etype != "SCRAP", Event.scrap_mode == "WHOLE"),
            Event.qty > alloc_expr,
        )
        .order_by(Event.created_at, Event.id)
    )
    if reversed_ids:
        stmt = stmt.where(Event.id.not_in(reversed_ids))
    rows = (await db.execute(stmt)).all()
    out: list[dict] = []
    for e, alloc_q in rows:
        rest = D(e.qty) - D(alloc_q)
        if rest > 0:
            out.append({"event": e, "rest": rest})
    return out


async def _root_erp_info(db: AsyncSession, line_id: int) -> tuple[str | None, int | None, int | None]:
    """返回领用行根行绑定的 (源出库单号, ErpLine.id, 金蝶分录内码 erp_entry_id)。"""
    line = await db.get(LedgerLine, line_id)
    if not line:
        return None, None, None
    root = await db.get(LedgerLine, line.root_id or line.id)
    if root and root.erp_line_id:
        eln = await db.get(ErpLine, root.erp_line_id)
        doc = await db.get(ErpDoc, eln.doc_id) if eln else None
        return (doc.no if doc else None), (eln.id if eln else None), (eln.erp_entry_id if eln else None)
    return None, None, None


async def _root_doc(db: AsyncSession, line_id: int) -> str | None:
    doc_no, _, _ = await _root_erp_info(db, line_id)
    return doc_no


def _match_tier(ln: ErpLine, ev_doc_no: str | None, ev_erp_entry_id: int | None) -> int:
    """退库单据行与中台事件的同源匹配优先级：0=精确命中源单分录内码，1=命中源单号，2=非同源/无源单。"""
    if ln.src_entry_id and ev_erp_entry_id and int(ln.src_entry_id) == int(ev_erp_entry_id):
        return 0
    if ln.src_bill_no and ev_doc_no and ln.src_bill_no == ev_doc_no:
        return 1
    return 2


async def allocate(db: AsyncSession, op: User, doc: ErpDoc, event_ids: list[int], kind: str = "RET") -> dict:
    """按物料把退库单（其他入库单 TL）行分摊到所选退库事件（支持良品退库与报废退库混合分摊）：
    有源单绑定信息（src_entry_id / src_bill_no）时优先同源匹配（精确分录行 > 同源单号 > 其他跨单），
    同层级内按事件时间先进先出；无源单信息时保持全局先进先出。"""
    require_perm(op, "disposal:allocate")
    if doc.doc_type != "TL":
        raise BizError("只能使用退库单（其他入库单）进行退库核销")
    if not doc.erp_approved:
        raise BizError(f"退库单 {doc.no} 在金蝶尚未审核或已作废，审核生效后才能分摊核销")
    events = [await db.get(Event, i) for i in event_ids]
    rev = await _reversed_ids(db)
    if not events or any(
        e is None or e.etype not in ("RETURN", "SCRAP") or e.status != "EFFECTIVE" or e.id in rev
        for e in events
    ):
        raise BizError("所选事件无效")
    if any(e.etype == "SCRAP" and e.scrap_mode != "WHOLE" for e in events):
        raise BizError("残料已按损耗清零，无需开具退库单")
    events.sort(key=lambda e: (e.created_at, e.id))
    by_mat: dict[int, list[Event]] = defaultdict(list)
    ev_src_info: dict[int, tuple[str | None, int | None, int | None]] = {}
    for e in events:
        by_mat[(await db.get(LedgerLine, e.line_id)).material_id].append(e)
        ev_src_info[e.id] = await _root_erp_info(db, e.line_id)
    doc_lines = list(
        (await db.scalars(select(ErpLine).where(ErpLine.doc_id == doc.id).order_by(ErpLine.line_no, ErpLine.id))).all()
    )
    line_by_id = {ln.id: ln for ln in doc_lines}
    created, leftover = [], []
    # 回执按退库事件汇总实际写入量。单据剩余容量与持有人仍待核销的数量是两个不同的值。
    event_qty: dict[int, Decimal] = defaultdict(Decimal)
    event_rest: dict[int, Decimal] = {}
    source_matched = 0
    for ln in doc_lines:
        rest = D(ln.qty) - await _allocated(db, erp_line_id=ln.id)
        pool = list(by_mat.get(ln.material_id, []))
        if ln.src_entry_id or ln.src_bill_no:
            pool.sort(key=lambda e: (_match_tier(ln, ev_src_info[e.id][0], ev_src_info[e.id][2]), e.created_at, e.id))
        for e in pool:
            if rest <= 0:
                break
            e_rest = D(e.qty) - await _allocated(db, event_id=e.id)
            if e_rest <= 0:
                continue
            q = min(rest, e_rest)
            alloc_kind = "SCRAP" if e.etype == "SCRAP" else "RET"
            a = DocAlloc(kind=alloc_kind, erp_line_id=ln.id, event_id=e.id, qty=q, cross_doc=False, created_by=op.id)
            db.add(a)
            await db.flush()
            created.append(a)
            event_qty[e.id] += q
            event_rest[e.id] = e_rest - q
            if _match_tier(ln, ev_src_info[e.id][0], ev_src_info[e.id][2]) < 2:
                source_matched += 1
            rest -= q
            if D(e.qty) - await _allocated(db, event_id=e.id) <= 0:
                await close_todos(db, "event", e.id, ("RETURN_DOC",))
        if rest > 0:
            leftover.append({"line_no": ln.line_no, "unallocated": str(rest)})
    # 跨单匹配：这张单据（含以前的分摊）实际摊到的事件来自不止一张出库单，或明示源单号与实际分摊出库单不一致
    all_allocs = list(
        (await db.scalars(select(DocAlloc).where(DocAlloc.erp_line_id.in_([ln.id for ln in doc_lines] or [0])))).all()
    )
    alloc_sources: dict[int, str | None] = {}
    for a in all_allocs:
        if a.event_id not in ev_src_info:
            ev_obj = await db.get(Event, a.event_id)
            alloc_sources[a.id] = await _root_doc(db, ev_obj.line_id) if ev_obj else None
        else:
            alloc_sources[a.id] = ev_src_info[a.event_id][0]
    multi_sources = len(set(alloc_sources.values())) > 1
    for a in all_allocs:
        eln = line_by_id.get(a.erp_line_id)
        src_mismatch = bool(eln and eln.src_bill_no and alloc_sources.get(a.id) and eln.src_bill_no != alloc_sources.get(a.id))
        a.cross_doc = multi_sources or src_mismatch
    await db.flush()
    await recon_api.run(db)
    return {
        "allocations": len(created),
        "event_results": [
            {"event_id": eid, "allocated": str(qty), "remaining": str(event_rest[eid])}
            for eid, qty in event_qty.items()
        ],
        "leftover": leftover,
        "cross_doc": any(a.cross_doc for a in created),
        "source_matched": source_matched,
    }


def _parse_alloc_qty(raw) -> Decimal:
    if isinstance(raw, bool) or raw is None:
        raise BizError("分摊数量无效")
    try:
        dec = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise BizError("分摊数量无效")
    if not dec.is_finite() or dec <= 0:
        raise BizError("分摊数量必须大于 0")
    q = D(dec)
    if q != dec or q <= 0:
        raise BizError("分摊数量最多保留 3 位小数")
    return q


async def allocate_manual(db: AsyncSession, op: User, items: list[dict]) -> dict:
    """按显式手动连线 (event_id ↔ erp_line_id, qty) 执行多对多退库核销（支持一次跨多张已审退库单原子提交）。

    硬校验：
    1. 全部事件必须为有效且未冲销的良品退库或整件报废退库；
    2. 全部退库单必须为 TL（其他入库单）且金蝶已审核未作废；
    3. 每条连线两端物料必须严格一致；
    4. 按事件与按退库单行分别汇总，均不得超出当前剩余可核/可摊量；
    软校验：自动重算每张退库单下分摊的 cross_doc 标记并刷新单据对账快照。
    """
    require_perm(op, "disposal:allocate")
    if not items:
        raise BizError("请至少建立一条核销连线")

    merged_pairs: dict[tuple[int, int], Decimal] = {}
    pair_order: list[tuple[int, int]] = []
    for raw in items:
        ev_id = int(raw["event_id"])
        ln_id = int(raw["erp_line_id"])
        q = _parse_alloc_qty(raw.get("qty"))
        key = (ev_id, ln_id)
        if key not in merged_pairs:
            merged_pairs[key] = D(0)
            pair_order.append(key)
        merged_pairs[key] += q

    rev = await _reversed_ids(db)
    ev_ids = list(dict.fromkeys(eid for eid, _ in pair_order))
    ln_ids = list(dict.fromkeys(lid for _, lid in pair_order))

    events_by_id = {e.id: e for e in (await db.scalars(select(Event).where(Event.id.in_(ev_ids)))).all()}
    if len(events_by_id) != len(ev_ids):
        raise BizError("所选退库记录不存在或已删除")

    ledger_ids = {e.line_id for e in events_by_id.values()}
    ledgers_by_id = {l.id: l for l in (await db.scalars(select(LedgerLine).where(LedgerLine.id.in_(ledger_ids)))).all()}
    for eid in ev_ids:
        e = events_by_id[eid]
        if e.etype not in ("RETURN", "SCRAP") or e.status != "EFFECTIVE" or e.id in rev:
            raise BizError("所选退库记录无效或已冲销")
        if e.etype == "SCRAP" and e.scrap_mode != "WHOLE":
            raise BizError("残料已按损耗清零，无需开具退库单")
        if e.line_id not in ledgers_by_id:
            raise BizError("退库记录缺少关联台账行")

    erp_lines_by_id = {ln.id: ln for ln in (await db.scalars(select(ErpLine).where(ErpLine.id.in_(ln_ids)))).all()}
    if len(erp_lines_by_id) != len(ln_ids):
        raise BizError("所选退库单明细行不存在")

    doc_ids = list(dict.fromkeys(ln.doc_id for ln in erp_lines_by_id.values()))
    docs_by_id = {d.id: d for d in (await db.scalars(select(ErpDoc).where(ErpDoc.id.in_(doc_ids)))).all()}
    for did in doc_ids:
        d = docs_by_id.get(did)
        if not d or d.doc_type != "TL":
            raise BizError("只能使用退库单（其他入库单）进行退库核销")
        if not d.erp_approved:
            raise BizError(f"退库单 {d.no} 在金蝶尚未审核或已作废，审核生效后才能分摊核销")

    req_by_event: dict[int, Decimal] = defaultdict(Decimal)
    req_by_line: dict[int, Decimal] = defaultdict(Decimal)
    for ev_id, ln_id in pair_order:
        q = merged_pairs[(ev_id, ln_id)]
        ev = events_by_id[ev_id]
        ev_ledger = ledgers_by_id[ev.line_id]
        ln = erp_lines_by_id[ln_id]
        if ev_ledger.material_id != ln.material_id:
            raise BizError("物料编码不一致，禁止跨物料连线核销")
        req_by_event[ev_id] += q
        req_by_line[ln_id] += q

    ev_rest_before: dict[int, Decimal] = {}
    for ev_id, want in req_by_event.items():
        ev = events_by_id[ev_id]
        rest = D(ev.qty) - await _allocated(db, event_id=ev_id)
        if rest <= 0 or want > rest:
            raise BizError(f"核销数量超出待核余量（当前剩余 {qs(max(D(0), rest))}，请求 {qs(want)}），请刷新后重试")
        ev_rest_before[ev_id] = rest

    ln_rest_before: dict[int, Decimal] = {}
    for ln_id, want in req_by_line.items():
        ln = erp_lines_by_id[ln_id]
        rest = D(ln.qty) - await _allocated(db, erp_line_id=ln_id)
        if rest <= 0 or want > rest:
            doc_no = docs_by_id[ln.doc_id].no
            raise BizError(f"退库单 {doc_no} 待摊余量不足（当前剩余 {qs(max(D(0), rest))}，请求 {qs(want)}），请刷新后重试")
        ln_rest_before[ln_id] = rest

    ev_src_info: dict[int, tuple[str | None, int | None, int | None]] = {}
    for ev_id in ev_ids:
        ev_src_info[ev_id] = await _root_erp_info(db, events_by_id[ev_id].line_id)

    created: list[DocAlloc] = []
    event_qty: dict[int, Decimal] = defaultdict(Decimal)
    event_rest: dict[int, Decimal] = {}
    doc_alloc_cnt: dict[int, int] = defaultdict(int)
    source_matched = 0

    for ev_id, ln_id in pair_order:
        q = merged_pairs[(ev_id, ln_id)]
        ev = events_by_id[ev_id]
        ln = erp_lines_by_id[ln_id]
        alloc_kind = "SCRAP" if ev.etype == "SCRAP" else "RET"
        a = DocAlloc(kind=alloc_kind, erp_line_id=ln.id, event_id=ev.id, qty=q, cross_doc=False, created_by=op.id)
        db.add(a)
        await db.flush()
        created.append(a)
        event_qty[ev.id] += q
        event_rest[ev.id] = ev_rest_before[ev.id] - event_qty[ev.id]
        doc_alloc_cnt[ln.doc_id] += 1
        if _match_tier(ln, ev_src_info[ev.id][0], ev_src_info[ev.id][2]) < 2:
            source_matched += 1

    for ev_id in ev_ids:
        if D(events_by_id[ev_id].qty) - await _allocated(db, event_id=ev_id) <= 0:
            await close_todos(db, "event", ev_id, ("RETURN_DOC",))

    # 逐张退库单重算跨单标记与剩余待摊量（与 allocate 口径一致）
    doc_results: list[dict] = []
    all_leftover: list[dict] = []
    created_by_doc: dict[int, list[DocAlloc]] = defaultdict(list)
    for a in created:
        created_by_doc[erp_lines_by_id[a.erp_line_id].doc_id].append(a)

    for did in doc_ids:
        d = docs_by_id[did]
        doc_lines = list(
            (await db.scalars(select(ErpLine).where(ErpLine.doc_id == d.id).order_by(ErpLine.line_no, ErpLine.id))).all()
        )
        line_by_id = {ln.id: ln for ln in doc_lines}
        all_allocs = list(
            (await db.scalars(select(DocAlloc).where(DocAlloc.erp_line_id.in_([ln.id for ln in doc_lines] or [0])))).all()
        )
        live_allocs = [a for a in all_allocs if a.event_id not in rev]
        alloc_sources: dict[int, str | None] = {}
        for a in live_allocs:
            if a.event_id not in ev_src_info:
                ev_obj = await db.get(Event, a.event_id)
                alloc_sources[a.id] = await _root_doc(db, ev_obj.line_id) if ev_obj else None
            else:
                alloc_sources[a.id] = ev_src_info[a.event_id][0]
        multi_sources = len(set(alloc_sources.values())) > 1
        for a in live_allocs:
            eln = line_by_id.get(a.erp_line_id)
            src_mismatch = bool(
                eln and eln.src_bill_no and alloc_sources.get(a.id) and eln.src_bill_no != alloc_sources.get(a.id)
            )
            a.cross_doc = multi_sources or src_mismatch

        doc_leftover: list[dict] = []
        for ln in doc_lines:
            rem = D(ln.qty) - await _allocated(db, erp_line_id=ln.id)
            if rem > 0:
                entry = {"erp_doc_no": d.no, "line_no": ln.line_no, "unallocated": str(rem)}
                doc_leftover.append(entry)
                all_leftover.append(entry)
        doc_results.append({
            "erp_doc_id": d.id,
            "erp_doc_no": d.no,
            "allocations": doc_alloc_cnt[d.id],
            "leftover": doc_leftover,
            "cross_doc": any(a.cross_doc for a in created_by_doc[d.id]),
        })

    await db.flush()
    await recon_api.run(db)
    return {
        "allocations": len(created),
        "doc_results": doc_results,
        "event_results": [
            {"event_id": eid, "allocated": str(qty), "remaining": str(event_rest[eid])}
            for eid, qty in event_qty.items()
        ],
        "leftover": all_leftover,
        "cross_doc": any(a.cross_doc for a in created),
        "source_matched": source_matched,
    }

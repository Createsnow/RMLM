"""退库核销（多对多分摊）：良品退库与报废退库统一核销退库单（其他入库单 TL）。"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import delete as sql_delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core.errors import BizError
from ....db.models import DocAlloc, ErpDoc, ErpLine, Event, LedgerLine, User
from ....platform.common import D, close_todos
from ....platform.policies import require_perm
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
    return set(
        (
            await db.scalars(
                select(Event.reverses_id).where(Event.etype == "REVERSAL", Event.status == "EFFECTIVE")
            )
        ).all()
    )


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


async def _effective_return_events(db: AsyncSession, etype: str | None = None) -> list[Event]:
    """查询有效的待核销退库事件（含良品退库 RETURN 与整件报废退库 SCRAP/WHOLE）。"""
    reversed_ids = await _reversed_ids(db)
    types = (etype,) if etype else ("RETURN", "SCRAP")
    evs = (
        await db.scalars(
            select(Event)
            .where(Event.etype.in_(types), Event.status == "EFFECTIVE")
            .order_by(Event.created_at, Event.id)
        )
    ).all()
    out: list[Event] = []
    for e in evs:
        if e.id in reversed_ids:
            continue
        if e.etype == "SCRAP" and e.scrap_mode != "WHOLE":
            continue
        out.append(e)
    return out


async def pending_events(db: AsyncSession, etype: str | None = None) -> list[dict]:
    """返回尚未摊满退库单（其他入库单）的退库事件（良品退库 + 报废退库）。"""
    events = await _effective_return_events(db, etype)
    if not events:
        return []
    # 首页汇总和退库明细都要读取整个池子。按事件批量汇总，保留原事件顺序和单条余量。
    allocated = dict((await db.execute(
        select(DocAlloc.event_id, func.sum(DocAlloc.qty))
        .where(DocAlloc.event_id.in_([e.id for e in events]))
        .group_by(DocAlloc.event_id)
    )).all())
    out = []
    for e in events:
        rest = D(e.qty) - D(allocated.get(e.id, 0))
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

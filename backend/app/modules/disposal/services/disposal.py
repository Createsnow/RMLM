"""退库多对多分摊、整件报废批次。"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core import clock
from ....core.errors import BizError
from ....db.models import DocAlloc, ErpDoc, ErpLine, Event, LedgerLine, ScrapBatch, User
from ....platform.common import D, close_todos, next_seq, qs
from ....platform.policies import require_perm
from ...recon import api as recon_api


async def _reversed_ids(db: AsyncSession) -> set[int]:
    return set((await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL", Event.status == "EFFECTIVE"))).all())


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


async def _effective_ids(db: AsyncSession, etype: str) -> list[Event]:
    reversed_ids = await _reversed_ids(db)
    evs = (await db.scalars(select(Event).where(Event.etype == etype, Event.status == "EFFECTIVE").order_by(Event.created_at, Event.id))).all()
    return [e for e in evs if e.id not in reversed_ids]


async def pending_events(db: AsyncSession, etype: str, scrap_whole_only: bool = True) -> list[dict]:
    out = []
    for e in await _effective_ids(db, etype):
        if etype == "SCRAP" and scrap_whole_only and e.scrap_mode != "WHOLE":
            continue
        rest = D(e.qty) - await _allocated(db, event_id=e.id)
        if rest > 0:
            out.append({"event": e, "rest": rest})
    return out


async def _root_erp_info(db: AsyncSession, line_id: int) -> tuple[str | None, int | None, int | None]:
    """返回领用行根行绑定的 (源领料单号, ErpLine.id, 金蝶分录内码 erp_entry_id)。"""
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
    """退废单据行与中台事件的同源匹配优先级：0=精确命中源单分录内码，1=命中源单号，2=非同源/无源单。"""
    if ln.src_entry_id and ev_erp_entry_id and int(ln.src_entry_id) == int(ev_erp_entry_id):
        return 0
    if ln.src_bill_no and ev_doc_no and ln.src_bill_no == ev_doc_no:
        return 1
    return 2


async def allocate(db: AsyncSession, op: User, doc: ErpDoc, event_ids: list[int], kind: str) -> dict:
    """按物料把 ERP 单据行分摊到所选事件：
    有源单绑定信息（src_entry_id / src_bill_no）时优先同源匹配（精确分录行 > 同源单号 > 其他跨单），
    同层级内按事件时间先进先出；无源单信息时保持全局先进先出。"""
    require_perm(op, "disposal:allocate")
    expected = {"RET": ("TL", "RETURN"), "SCRAP": ("BF", "SCRAP")}[kind]
    if doc.doc_type != expected[0]:
        raise BizError("单据类型与分摊类型不一致")
    if not doc.erp_approved:
        # 蓝图：未挂已审核 ERP 单据的行不得结案——金蝶尚未审核或已作废的单据不能拿来核销
        raise BizError(f"单据 {doc.no} 在金蝶尚未审核或已作废，审核生效后才能分摊核销")
    events = [await db.get(Event, i) for i in event_ids]
    rev = await _reversed_ids(db)
    if not events or any(e is None or e.etype != expected[1] or e.status != "EFFECTIVE" or e.id in rev
                         for e in events):
        raise BizError("所选事件无效")
    if kind == "SCRAP" and any(e.scrap_mode != "WHOLE" for e in events):
        raise BizError("残料报废不开 ERP 报废单")
    events.sort(key=lambda e: (e.created_at, e.id))
    by_mat: dict[int, list[Event]] = defaultdict(list)
    ev_src_info: dict[int, tuple[str | None, int | None, int | None]] = {}
    for e in events:
        by_mat[(await db.get(LedgerLine, e.line_id)).material_id].append(e)
        ev_src_info[e.id] = await _root_erp_info(db, e.line_id)
    doc_lines = list((await db.scalars(select(ErpLine).where(ErpLine.doc_id == doc.id).order_by(ErpLine.line_no, ErpLine.id))).all())
    line_by_id = {ln.id: ln for ln in doc_lines}
    created, leftover = [], []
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
            a = DocAlloc(kind=kind, erp_line_id=ln.id, event_id=e.id, qty=q, cross_doc=False, created_by=op.id)
            db.add(a)
            await db.flush()
            created.append(a)
            if _match_tier(ln, ev_src_info[e.id][0], ev_src_info[e.id][2]) < 2:
                source_matched += 1
            rest -= q
            if D(e.qty) - await _allocated(db, event_id=e.id) <= 0:
                await close_todos(db, "event", e.id, ("RETURN_DOC",))
        if rest > 0:
            leftover.append({"line_no": ln.line_no, "unallocated": str(rest)})
    # 跨单匹配：这张单据（含以前的分摊）实际摊到的事件来自不止一张领料单，或明示源单号与实际分摊领料单不一致
    all_allocs = list((await db.scalars(select(DocAlloc).where(DocAlloc.erp_line_id.in_([ln.id for ln in doc_lines] or [0])))).all())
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
    return {"allocations": len(created), "leftover": leftover,
            "cross_doc": any(a.cross_doc for a in created),
            "source_matched": source_matched}


def iso_week(d) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


async def build_batches(db: AsyncSession) -> list[ScrapBatch]:
    """每周按箱号汇总待处置的整件报废，生成批次清单。"""
    in_batch: set[int] = set()
    for b in (await db.scalars(select(ScrapBatch))).all():
        in_batch.update(b.event_ids or [])
    groups: dict[str, list[int]] = defaultdict(list)
    for item in await pending_events(db, "SCRAP"):
        e = item["event"]
        if e.id not in in_batch:
            groups[e.box or "未指定"].append(e.id)
    week = iso_week(clock.today())
    out = []
    for box, ids in groups.items():
        b = ScrapBatch(no=f"SB-{week}-{await next_seq(db, 'SB' + week):03d}", box=box, week=week, event_ids=ids)
        db.add(b)
        out.append(b)
    await db.flush()
    return out


async def bind_batch(db: AsyncSession, op: User, batch: ScrapBatch, doc: ErpDoc) -> dict:
    """批次挂 ERP 报废单。报废单数量不够摊完整个批次时，批次保持未核销，可再挂下一张报废单；
    全部摊完才置为已核销（否则剩下的明细既不在新批次里、也挂不了单，永远停在"待单据处置"）。"""
    if batch.status == "BOUND":
        raise BizError("该批次已核销")
    # 批次生成后其中某笔报废被冲销：该笔不再需要报废单，只拿其余明细去摊（否则整批"所选事件无效"、永远挂不了单）
    rev = await _reversed_ids(db)
    live = [i for i in batch.event_ids if i not in rev]
    if not live:
        raise BizError("该批次的整件报废已全部冲销，无需挂报废单")
    res = await allocate(db, op, doc, live, "SCRAP")
    batch.erp_doc_id = doc.id
    rest = D(0)
    for i in live:
        ev = await db.get(Event, i)
        rest += D(ev.qty) - await _allocated(db, event_id=i)
    if rest <= 0:
        batch.status = "BOUND"
    res["batch_rest"] = qs(max(rest, D(0)))
    return res

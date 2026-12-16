"""结存与状态推导（只读计算，不落库）。

结存 = 领用 − 耗用（含损耗）− 拆出 − 退库 − 报废；被有效冲销的事件不计入。
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import delete as sql_delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....core import clock
from ....core.errors import BizError, forbid
from ....db.models import DocAlloc, Event, LedgerLine, Material, MaterialCode, ReqItem, Requisition, User
from ....platform import wms
from ....platform.common import D, close_todos, new_code, new_line_no, purge_todos
from ....platform.hooks import cleanup_event_allocs, emit_recon_refresh, emit_req_line_deleted
from ....platform.policies import is_admin, visible_user_ids

STOCK_TYPES = {"CONSUME", "SPLIT_OUT", "RETURN", "SCRAP"}
ACTION_TYPES = STOCK_TYPES | {"SIGN", "HOLD", "MOVE", "TRANSFER_OK", "QCONFIRM", "CONCLUSION"}
STATUS_NAMES = {
    "S0": "待签收", "S1": "在制未使用", "S2": "使用中", "S3": "WIP 暂存", "S4": "已转交",
    "S5": "超期未结案", "S6": "待单据处置", "S7": "已结案", "VOID": "已作废",
}


@dataclass
class Calc:
    consumed: Decimal = D(0)  # 正常耗用
    loss: Decimal = D(0)  # 损耗（含残料）
    split_out: Decimal = D(0)
    returned: Decimal = D(0)
    scrapped: Decimal = D(0)  # 整件报废
    balance: Decimal = D(0)
    return_pending: Decimal = D(0)  # 退库未挂 ERP 单的数量
    scrap_pending: Decimal = D(0)  # 整件报废未挂 ERP 单的数量
    last_action_at: object = None
    proxy_events: int = 0
    events: list = field(default_factory=list)


def effective(events: list[Event]) -> list[Event]:
    reversed_ids = {e.reverses_id for e in events if e.etype == "REVERSAL" and e.status == "EFFECTIVE"}
    return [e for e in events if e.status == "EFFECTIVE" and e.id not in reversed_ids and e.etype != "REVERSAL"]


async def alloc_map(db: AsyncSession, event_ids: list[int], lock: bool = False) -> dict[int, Decimal]:
    if not event_ids:
        return {}
    q = select(DocAlloc.event_id, DocAlloc.qty).where(DocAlloc.event_id.in_(event_ids))
    out: dict[int, Decimal] = {}
    for eid, qty in (await db.execute(q.with_for_update(read=True) if lock else q)).all():
        out[eid] = out.get(eid, D(0)) + D(qty)
    return out


def calc(line: LedgerLine, events: list[Event], allocs: dict[int, Decimal]) -> Calc:
    c = Calc(events=events)
    for e in effective(events):
        q = D(e.qty)
        if e.etype == "CONSUME":
            if e.is_loss:
                c.loss += q
            else:
                c.consumed += q
        elif e.etype == "SPLIT_OUT":
            c.split_out += q
        elif e.etype == "RETURN":
            c.returned += q
            c.return_pending += max(D(0), q - allocs.get(e.id, D(0)))
        elif e.etype == "SCRAP":
            c.scrapped += q
            c.scrap_pending += max(D(0), q - allocs.get(e.id, D(0)))
        if e.etype in ACTION_TYPES:
            c.last_action_at = e.created_at
        if e.is_proxy:
            c.proxy_events += 1
    c.balance = D(line.qty) - c.consumed - c.loss - c.split_out - c.returned - c.scrapped
    return c


def is_overdue(line: LedgerLine, c: Calc, today: date | None = None) -> bool:
    today = today or clock.today()
    return line.signed and not line.voided and c.balance > 0 and today > line.due_date


def status_of(line: LedgerLine, c: Calc, today: date | None = None) -> str:
    if line.voided:
        return "VOID"
    if not line.signed:
        return "S0"
    if c.balance <= 0:
        if c.return_pending > 0 or c.scrap_pending > 0:
            return "S6"
        return "S7"
    if is_overdue(line, c, today):
        return "S5"
    last = None
    for e in effective(c.events):
        if e.etype in {"CONSUME", "HOLD", "MOVE", "TRANSFER_OK", "RETURN", "SCRAP", "SPLIT_OUT"}:
            last = e.etype
    if last in {"HOLD", "MOVE"}:
        return "S3"
    if any(e.etype == "TRANSFER_OK" for e in effective(c.events)):
        return "S4"
    if c.consumed + c.loss + c.split_out + c.returned + c.scrapped > 0:
        return "S2"
    return "S1"


def code_state(code: MaterialCode, line: LedgerLine, c: Calc) -> str:
    if code.replaced:
        return "B4"
    if c.balance <= 0:
        last = None
        for e in effective(c.events):
            if e.etype in STOCK_TYPES:
                last = e.etype
        return {"RETURN": "B6", "SCRAP": "B7"}.get(last, "B5")
    if c.consumed + c.loss + c.split_out + c.returned + c.scrapped > 0:
        return "B3"
    return "B2"


async def load(db: AsyncSession, lines: list[LedgerLine], lock: bool = False) -> dict[int, Calc]:
    """批量计算一组行的结存。lock=True 用锁定读取（读最新已提交的数据）：动作校验结存时用，
    配合行锁，避免 MySQL 可重复读下读到本事务开始时的旧快照、把并发提交的事件漏算。"""
    ids = [l.id for l in lines]
    if not ids:
        return {}
    q = select(Event).where(Event.line_id.in_(ids)).order_by(Event.id)
    if lock:
        q = q.with_for_update(read=True)
    events = list((await db.scalars(q)).all())
    by_line: dict[int, list[Event]] = {i: [] for i in ids}
    for e in events:
        by_line[e.line_id].append(e)
    allocs = await alloc_map(db, [e.id for e in events if e.etype in ("RETURN", "SCRAP")], lock=lock)
    return {l.id: calc(l, by_line[l.id], allocs) for l in lines}


async def load_one(db: AsyncSession, line: LedgerLine, lock: bool = False) -> Calc:
    return (await load(db, [line], lock=lock))[line.id]


async def scoped_lines(db: AsyncSession, user: User, include_void: bool = False) -> list[LedgerLine]:
    q = select(LedgerLine).options(noload(LedgerLine.events))
    if not include_void:
        q = q.where(LedgerLine.voided.is_(False))
    ids = await visible_user_ids(db, user)
    if ids is not None:
        q = q.where((LedgerLine.holder_id.in_(ids)) | (LedgerLine.user_id.in_(ids)))
    return list((await db.scalars(q.order_by(LedgerLine.id.desc()))).all())


async def create_line(db: AsyncSession, op: User | None, req: Requisition, item: ReqItem, qty, erp_line) -> LedgerLine:
    """生成领用行。op 为空表示系统按金蝶单据自动生成（没有经手的领料专员）。"""
    m = await db.get(Material, item.material_id)
    price = erp_line.unit_price if erp_line is not None and erp_line.unit_price is not None else m.unit_price
    line = LedgerLine(
        code=await new_line_no(db) if wms.enabled() else await new_code(db),
        level=1,
        requisition_id=req.id,
        req_item_id=item.id,
        erp_line_id=erp_line.id if erp_line is not None else None,
        project_id=req.project_id,
        material_id=item.material_id,
        qty=D(qty),
        unit_price=price,
        user_id=req.user_id,
        holder_id=req.user_id,
        due_date=req.expected_return,
        long_cycle=req.long_cycle,
        long_cycle_max=req.expected_return if req.long_cycle else None,
        issued_by=op.id if op else None,
        self_issue=(op is not None and op.id == req.user_id),
    )
    db.add(line)
    await db.flush()
    line.root_id = line.id
    if not wms.enabled():  # 接了仓储：签收时扫仓储条码再建码
        db.add(MaterialCode(code=line.code, line_id=line.id, layer=1, qty_init=D(qty), source="RM"))
    await db.flush()
    return line


async def delete_unsigned_line(db: AsyncSession, line: LedgerLine) -> None:
    """撤绑未签收领用行时清理该行及其关联物料码。"""
    await db.execute(sql_delete(MaterialCode).where(MaterialCode.line_id == line.id))
    await db.delete(line)
    await db.flush()


async def _collect_line_tree(db: AsyncSession, seed_ids: list[int]) -> list[LedgerLine]:
    """收集给定领用行及其全部拆分子行（按层级向上锁定待删集合，保证不留孤儿自引子行）。"""
    clean_ids = list(dict.fromkeys(int(i) for i in seed_ids if i is not None))
    if not clean_ids:
        return []
    found: dict[int, LedgerLine] = {}
    frontier = clean_ids
    while frontier:
        rows = list(
            (
                await db.scalars(
                    select(LedgerLine)
                    .options(noload(LedgerLine.events))
                    .where(
                        or_(
                            LedgerLine.id.in_(frontier),
                            LedgerLine.parent_id.in_(frontier),
                            LedgerLine.root_id.in_(frontier),
                        )
                    )
                )
            ).all()
        )
        next_frontier: list[int] = []
        for ln in rows:
            if ln.id not in found:
                found[ln.id] = ln
                next_frontier.append(ln.id)
        frontier = next_frontier
    return sorted(found.values(), key=lambda x: x.id)


async def delete_lines_cascade(db: AsyncSession, line_ids: list[int]) -> dict:
    """级联物理删除指定领用行及其全部拆分子行、物料码、流转事件、退库分摊及关联待办。
    保留金蝶只读单据镜像（erp_doc / erp_line），自动释放原绑定与退库分摊。"""
    lines = await _collect_line_tree(db, line_ids)
    if not lines:
        return {
            "deleted_lines": 0,
            "deleted_events": 0,
            "deleted_allocs": 0,
            "codes": [],
            "req_codes": {},
        }
    all_ids = [ln.id for ln in lines]
    codes = [ln.code for ln in lines]
    req_codes: dict[int, list[str]] = {}
    for ln in lines:
        if ln.requisition_id:
            req_codes.setdefault(int(ln.requisition_id), []).append(ln.code)

    event_ids = list((await db.scalars(select(Event.id).where(Event.line_id.in_(all_ids)))).all())
    alloc_count = await cleanup_event_allocs(db, event_ids)

    for eid in event_ids:
        await close_todos(db, "event", eid)
        await purge_todos(db, "event", eid)
    for lid in all_ids:
        await close_todos(db, "line", lid)
        await purge_todos(db, "line", lid)

    await db.execute(sql_delete(MaterialCode).where(MaterialCode.line_id.in_(all_ids)))
    if event_ids:
        await db.execute(sql_delete(Event).where(Event.id.in_(event_ids)))
    await db.execute(sql_delete(LedgerLine).where(LedgerLine.id.in_(all_ids)))
    await db.flush()
    return {
        "deleted_lines": len(all_ids),
        "deleted_events": len(event_ids),
        "deleted_allocs": alloc_count,
        "codes": codes,
        "req_codes": req_codes,
    }


async def delete_lines_for_requisition(db: AsyncSession, req_id: int) -> dict:
    """按领料申请 ID 级联删除该申请名下全部领用行（含子行）及下游事件、分摊与待办。"""
    line_ids = list((await db.scalars(select(LedgerLine.id).where(LedgerLine.requisition_id == req_id))).all())
    if not line_ids:
        return {"deleted_lines": 0, "deleted_events": 0, "deleted_allocs": 0}
    res = await delete_lines_cascade(db, line_ids)
    return {
        "deleted_lines": res["deleted_lines"],
        "deleted_events": res["deleted_events"],
        "deleted_allocs": res["deleted_allocs"],
    }


async def admin_delete_lines(db: AsyncSession, op: User, line_ids: list[int], reason: str = "") -> dict:
    """系统管理员强制删除单条或多条任意状态领用台账行（级联清理子行、事件、分摊与待办，并刷新对账）。"""
    if not is_admin(op):
        raise forbid("仅系统管理员可删除领用台账行")
    clean_ids = list(dict.fromkeys(int(i) for i in line_ids if i is not None))
    if not clean_ids:
        raise BizError("请先选择要删除的领用行")
    res = await delete_lines_cascade(db, clean_ids)
    if res["deleted_lines"] > 0:
        for rid, rcodes in res["req_codes"].items():
            await emit_req_line_deleted(db, rid, op, rcodes, reason)
        await emit_recon_refresh(db)
    return {
        "ok": True,
        "deleted_lines": res["deleted_lines"],
        "deleted_events": res["deleted_events"],
        "deleted_allocs": res["deleted_allocs"],
        "codes": res["codes"],
    }


async def admin_delete_line_request(db: AsyncSession, op: User, ev: Event) -> None:
    """系统管理员删除待审核的续期 / 改归还日申请任务。"""
    if not is_admin(op):
        raise forbid("仅系统管理员可删除延期/续期申请")
    if ev.etype not in ("RENEW", "DUE_CHANGE"):
        raise BizError("该事件不是续期或改归还日申请")
    if ev.status != "PENDING":
        raise BizError("仅待审核状态的续期/改归还日申请可删除")
    await close_todos(db, "event", ev.id)
    await purge_todos(db, "event", ev.id)
    await db.delete(ev)
    await db.flush()


async def admin_delete_reversal(db: AsyncSession, op: User, ev: Event) -> None:
    """系统管理员删除待复核或已驳回的冲销任务。"""
    if not is_admin(op):
        raise forbid("仅系统管理员可删除冲销任务")
    if ev.etype != "REVERSAL":
        raise BizError("该事件不是冲销记录")
    if ev.status == "EFFECTIVE":
        raise BizError("已生效的冲销记录不可单独删除；如需彻底清理请直接删除对应领用台账行")
    await close_todos(db, "event", ev.id)
    await purge_todos(db, "event", ev.id)
    await db.delete(ev)
    await db.flush()

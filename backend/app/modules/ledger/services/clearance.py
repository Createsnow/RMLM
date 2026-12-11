"""离职 / 调岗清零检查（独立业务域，不依赖企微等外部系统）。

账号停用、离职检查页、企微离职同步、定时待办清理均统一调用本模块。
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....api.serial import s
from ....db.models import Event, LedgerLine, Requisition, User
from ....platform.queries import req_issue_done
from . import ledger


async def open_lines(db: AsyncSession, user_id: int) -> list[LedgerLine]:
    """名下未清零的行（含未签收）。离职 / 调岗前必须清零。"""
    lines = list((await db.scalars(select(LedgerLine).where(LedgerLine.holder_id == user_id, LedgerLine.voided.is_(False)))).all())
    calcs = await ledger.load(db, lines)
    return [l for l in lines if calcs[l.id].balance > 0 or not l.signed]


async def offboard_blockers(db: AsyncSession, user_id: int) -> dict[str, list]:
    """离职 / 调岗前必须清理的事项（业务确认 2026-11-25）：
    - lines：名下未清零的行；
    - transfers：别人转给他、还没确认的转交（须由发起人撤回或本人拒绝）；
    - reqs：本人还没开完单的申请（待审核，或审核通过未开够数量；须撤回）。
    """
    transfers = list(
        (
            await db.scalars(
                select(Event).where(
                    Event.etype == "TRANSFER_REQ",
                    Event.status == "PENDING",
                    Event.to_user_id == user_id,
                )
            )
        ).all()
    )
    cand_reqs = (
        await db.scalars(
            select(Requisition).where(
                Requisition.user_id == user_id,
                Requisition.status.in_(("PENDING", "APPROVED")),
            )
        )
    ).all()
    reqs = [r for r in cand_reqs if r.status == "PENDING" or not await req_issue_done(db, r)]
    return {"lines": await open_lines(db, user_id), "transfers": transfers, "reqs": reqs}


def blockers_text(b: dict) -> str:
    parts = []
    if b["lines"]:
        parts.append(f"名下还有 {len(b['lines'])} 行未清零（须退库或转交）")
    if b["transfers"]:
        parts.append(f"有 {len(b['transfers'])} 笔转给他的转交待确认（须拒绝或由发起人撤回）")
    if b["reqs"]:
        pending_nos = [r.no for r in b["reqs"] if r.status == "PENDING"]
        approved_nos = [r.no for r in b["reqs"] if r.status == "APPROVED"]
        if pending_nos:
            parts.append(f"有 {len(pending_nos)} 张待审核申请（{'、'.join(pending_nos)}，须撤回或审批完结）")
        if approved_nos:
            parts.append(f"有 {len(approved_nos)} 张已通过未开完申请（{'、'.join(approved_nos)}，须由领料专员退单打回或完成开单）")
    return "；".join(parts)


async def clearance_report(db: AsyncSession, user_id: int) -> dict:
    """生成可供离职检查页与账号停用校验直接使用的格式化清零报告。"""
    b = await offboard_blockers(db, user_id)
    calcs = await ledger.load(db, b["lines"])
    transfer_rows = []
    for e in b["transfers"]:
        ln = await db.get(LedgerLine, e.line_id)
        holder = await db.get(User, e.holder_id)
        transfer_rows.append({"event_id": e.id, "code": ln.code, "from": holder.name})
    return {
        "lines": [{"id": l.id, "code": l.code, "balance": s(calcs[l.id].balance)} for l in b["lines"]],
        "transfers": transfer_rows,
        "reqs": [{"id": r.id, "no": r.no, "status": r.status} for r in b["reqs"]],
        "text": blockers_text(b),
    }

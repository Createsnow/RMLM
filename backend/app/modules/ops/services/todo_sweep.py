"""处置类待办的自动关闭。

这些待办不能手动关（"待办事项需完成对应操作后自动关闭"），而通用升级规则是 48 小时升级直属上级、
3 天进三级挂账通知管理员。事情办完了（行已清零、归还日已延后、事件已冲销、单据已反审核、名下已清零……）
却不关，就会把已经处理好的事一路升级上去，周报三级挂账清单也越积越多。

两个入口：
- sweep_line：领用行上的动作做完后立即调用，待办当场消失；
- sweep：每 15 分钟巡检（在升级之前）兜底，覆盖不经过行动作的变化（改归还日审核、冲销复核、
  金蝶反审核、项目重新打开、离职人员名下被转走等）。
"""
import re
from datetime import timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core import clock
from ....core.config import settings
from ....db.models import ErpDoc, ErpLine, Event, LedgerLine, Project, Requisition, Todo
from ....platform.common import D, close_todos, close_todos_bulk, period_of
from ....platform.queries import list_period_closes, managed_recon_doc_ids
from ...disposal import api as disposal_api
from ...ledger import api as ledger
from ...requisition import api as requisition_api

# 挂在领用行上、条件消失即可关闭的待办
LINE_KINDS = ("OVERDUE", "MUST_RETURN", "PROJECT_CLOSED", "RENEW_REMIND", "LAB_CONCLUSION")
_RD_BILL_TYPES = ("研发测试其他出库单", "客供领料其他出库单")
_REQ_NO = re.compile(r"(?<![A-Za-z0-9])REQ-\d{8}-\d{4,}(?![A-Za-z0-9])")


async def unbound_alert_rows(db: AsyncSession, *, existing_only: bool = False) -> list[tuple[int, int, str]]:
    """仅限制自动催办。金蝶底账和未绑定查询仍可查全部出库行。"""
    managed = managed_recon_doc_ids().subquery()
    # 手工录入和应急导入均由中台发起。历史补拉只在已有有效绑定时提醒同单漏绑。
    # 出库镜像只保存 FBillTypeID.FName，类型线索用本地名称精确匹配。
    direct = or_(
        managed.c.doc_id.is_not(None),
        ErpDoc.source.in_(("MANUAL", "IMPORT")),
        and_(ErpDoc.source == "API", ErpDoc.erp_bill_type.in_(settings.k3_ll_bill_types or _RD_BILL_TYPES)),
    )
    bound = select(LedgerLine.erp_line_id).where(LedgerLine.erp_line_id.is_not(None))
    stmt = (
        select(ErpLine.id, ErpLine.line_no, ErpDoc.no, ErpDoc.doc_date, ErpDoc.remark, direct.label("direct"))
        .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
        .outerjoin(managed, managed.c.doc_id == ErpDoc.id)
        .where(
            ErpDoc.doc_type.in_(("LL", "AB")),
            ErpDoc.erp_doc_status == "C",
            or_(ErpDoc.erp_cancel_status.is_(None), ErpDoc.erp_cancel_status != "B"),
            ErpDoc.created_at < clock.now() - timedelta(hours=24),
            ErpLine.qty > 0,
            ErpLine.id.not_in(bound),
            or_(direct, and_(ErpDoc.source == "API", ErpDoc.remark.like("%REQ-%"))),
        )
    )
    if existing_only:
        stmt = stmt.where(ErpLine.id.in_(select(Todo.ref_id).where(
            Todo.ref_type == "erpline", Todo.state == "OPEN", Todo.kind.in_(("ERP_UNBOUND", "NOTICE")),
        )))
    rows = (await db.execute(stmt)).all()
    if not rows:
        return []
    closed = {p for p, info in (await list_period_closes(db)).items() if info.get("closed")}
    if closed:
        rows = [row for row in rows if period_of(row.doc_date) not in closed]
    # 合单备注可包含多个申请号。按单提取并批量核实，避免把截断号、撤销及退回的申请当作业务依据。
    refs: dict[str, set[str]] = {}
    for row in rows:
        if not row.direct and row.no not in refs:
            refs[row.no] = set(_REQ_NO.findall(row.remark or ""))
    nos = sorted({no for values in refs.values() for no in values})
    active: set[str] = set()
    for i in range(0, len(nos), 500):
        active.update((await db.scalars(select(Requisition.no).where(
            Requisition.no.in_(nos[i:i + 500]), Requisition.status.in_(("PENDING", "APPROVED")),
        ))).all())
    return [(row.id, row.line_no, row.no) for row in rows if row.direct or active.intersection(refs[row.no])]


async def sweep_unbound(db: AsyncSession, queued_only: bool = False) -> None:
    """批量收口已补登、反审核、删行或失去业务线索的漏绑待办及其二级升级、三级挂账。"""
    stmt = select(Todo.ref_id).where(
        Todo.ref_type == "erpline", Todo.ref_id.is_not(None), Todo.state == "OPEN",
        or_(Todo.kind == "ERP_UNBOUND", and_(Todo.kind == "NOTICE", Todo.title.startswith("【三级挂账】"))),
    )
    if queued_only:
        stmt = stmt.where(Todo.push_state.in_(("PENDING", "WAIT")))
    refs = set((await db.scalars(stmt.distinct())).all())
    if not refs:
        return
    live = {line_id for line_id, _, _ in await unbound_alert_rows(db, existing_only=True)}
    await close_todos_bulk(db, "erpline", sorted(refs - live), ("ERP_UNBOUND",))


async def _line_done_kinds(db: AsyncSession, line: LedgerLine, c: ledger.Calc) -> list[str]:
    today, now = clock.today(), clock.now()
    cleared = line.voided or c.balance <= 0
    done = []
    if cleared or not ledger.is_overdue(line, c, today):
        done.append("OVERDUE")  # 已清零，或改归还日 / 续期后不再超期
    if cleared:
        done += ["MUST_RETURN", "PROJECT_CLOSED", "RENEW_REMIND"]
    else:
        proj = await db.get(Project, line.project_id)
        if not proj.closed:
            done.append("PROJECT_CLOSED")  # 项目重新打开
        if not line.long_cycle or not line.long_cycle_max or (line.long_cycle_max - today).days > 30:
            done.append("RENEW_REMIND")  # 已续期，离最长期限超过 30 天
    LAB_CONCLUSION_DAYS, lab_pending = ledger.LAB_CONCLUSION_DAYS, ledger.lab_pending

    if line.voided or not any(e.created_at < now - timedelta(days=LAB_CONCLUSION_DAYS)
                              for e in await lab_pending(db, [line.id])):
        done.append("LAB_CONCLUSION")  # 超 30 天未回填的 D02 耗用已回填或已被冲销
    return done


async def _close_line(db: AsyncSession, line: LedgerLine, c: ledger.Calc) -> None:
    kinds = await _line_done_kinds(db, line, c)
    if kinds:
        await close_todos(db, "line", line.id, tuple(kinds))


async def sweep_line(db: AsyncSession, line: LedgerLine) -> None:
    await _close_line(db, line, await ledger.load_one(db, line))


async def sweep(db: AsyncSession) -> None:
    await sweep_unbound(db)
    open_todos = list((await db.scalars(select(Todo).where(Todo.state == "OPEN", Todo.is_notice.is_(False), Todo.kind.in_(
        LINE_KINDS + ("RETURN_DOC", "OFFBOARD", "ISSUE"))))).all())
    # 1. 领用行上的
    line_ids = {t.ref_id for t in open_todos if t.ref_type == "line" and t.kind in LINE_KINDS}
    lines = list((await db.scalars(select(LedgerLine).where(LedgerLine.id.in_(line_ids)))).all()) if line_ids else []
    calcs = await ledger.load(db, lines)
    for line in lines:
        await _close_line(db, line, calcs[line.id])
    # 2. 待开退料单：退库事件已被冲销或已摊满退料单（摊满时 allocate 已关；这里兜底冲销的情况）
    reversed_ids = set((await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL",
                                                                         Event.status == "EFFECTIVE"))).all())
    ev_ids = {t.ref_id for t in open_todos if t.kind == "RETURN_DOC" and t.ref_type == "event"}
    for e in ((await db.scalars(select(Event).where(Event.id.in_(ev_ids)))).all() if ev_ids else []):
        if e.id in reversed_ids or e.status != "EFFECTIVE" or D(e.qty) - await disposal_api._allocated(db, event_id=e.id) <= 0:
            await close_todos(db, "event", e.id, ("RETURN_DOC",))
    # 3. 离职清零：名下已清零、没有待他确认的转交、没有未开完单的申请（下次通讯录同步时停用账号）
    for uid in {t.ref_id for t in open_todos if t.kind == "OFFBOARD" and t.ref_type == "user"}:
        if not any((await ledger.offboard_blockers(db, uid)).values()):
            await close_todos(db, "user", uid, ("OFFBOARD",))
    # 4. 待开单：已开够申请数量（含金蝶自动绑定）或申请已撤回
    req_ids = {t.ref_id for t in open_todos if t.kind == "ISSUE" and t.ref_type == "req"}
    for r in ((await db.scalars(select(Requisition).where(Requisition.id.in_(req_ids)))).all() if req_ids else []):
        await requisition_api.close_issue_if_done(db, r)
    await db.flush()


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
from sqlalchemy.orm import aliased

from ....core import clock
from ....core.config import settings
from ....db.models import ErpDoc, ErpLine, Event, LedgerLine, Project, Requisition, Todo, User
from ....platform.common import D, add_todos_bulk, close_todo_ids, close_todos, close_todos_bulk, period_of
from ....platform.policies import has_perm
from ....platform.policies.eligibility import eligible_ids
from ....platform.policies.ops_alerts import OPS_ALERT_KINDS
from ....platform.queries import list_period_closes, managed_recon_doc_ids
from ...disposal import api as disposal_api
from ...ledger import api as ledger
from ...requisition import api as requisition_api

# 挂在领用行上、条件消失即可关闭的待办
LINE_KINDS = ("OVERDUE", "PROJECT_CLOSED", "RENEW_REMIND", "LAB_CONCLUSION")
_RD_BILL_TYPES = ("研发测试其他出库单", "客供领料其他出库单")
_REQ_NO = re.compile(r"(?<![A-Za-z0-9])REQ-\d{8}-\d{4,}(?![A-Za-z0-9])")


async def sync_assignments(db: AsyncSession) -> None:
    """跨模块按未结业务核对归属。待核销和待指派可以从业务表恢复，即使原先空岗。"""
    eligible = await eligible_ids(db)
    users = [u for u in await db.scalars(select(User).where(User.active.is_(True))) if u.id in eligible]
    admins = {u.id for u in users if "ADMIN" in u.role_set}

    def pool(role, permission):
        return {u.id for u in users if role in u.role_set and has_perm(u, permission)} or admins

    keepers = pool("KEEPER", "disposal:allocate")
    assigners = pool("KEEPER", "transfer:assign")
    issuers = pool("KEEPER", "issue:view")
    erp_viewers = pool("KEEPER", "erp:view")
    finance = pool("FINANCE", "recon:close")
    reviewers = pool("APPROVER", "team:unfreeze")
    tasks = await ledger.Assignments.load(db, (
        "RETURN_DOC", "TRANSFER_ASSIGN", "ERP_UNBOUND", "ERP_UNPOSTED", "CLOSE_REMIND",
        "UNFREEZE", *OPS_ALERT_KINDS, "OFFBOARD",
    ))
    live_events = set()
    for item in await disposal_api.pending_events(db):
        e = item["event"]
        key = ("RETURN_DOC", "event", e.id)
        live_events.add(key)
        label = "良品" if e.etype == "RETURN" else "报废"
        tasks.sync(key, keepers, title=f"待核销退库（{label}）：{e.code} 退 {e.qty}",
                   created=e.created_at, due=e.created_at + timedelta(hours=48))
    transfers = await db.scalars(select(Event).where(
        Event.etype == "TRANSFER_REQ", Event.status == "PENDING", Event.to_user_id.is_(None),
    ))
    for e in transfers:
        key = ("TRANSFER_ASSIGN", "event", e.id)
        live_events.add(key)
        tasks.sync(key, assigners, title=f"外部受让待认领：{e.code} → {(e.extra or {}).get('external', '')}",
                   created=e.created_at, due=e.created_at + timedelta(hours=48))
    frozen = {u.id: u for u in await db.scalars(select(User).where(User.frozen.is_(True), User.active.is_(True)))}
    for uid, u in frozen.items():
        managers = {u.manager_id} if u.manager_id in eligible else (reviewers - {uid}) or (admins - {uid})
        tasks.sync(("UNFREEZE", "user", uid), managers, title=f"{u.name} 已被冻结新领用，请处理后解冻",
                   created=u.frozen_at)
    offboard_ids = {key[2] for key in tasks.groups if key[0] == "OFFBOARD"}
    supervisors = dict((await db.execute(select(User.id, User.manager_id).where(
        User.id.in_(offboard_ids), User.active.is_(True),
    ))).all()) if offboard_ids else {}
    for key in tasks.groups:
        kind, ref_type, ref_id = key
        if kind == "OFFBOARD":
            # 局部企微同步可能明确排除一位仍标为启用的上级，保留该次指定的管理员兜底。
            previous = {t.user_id for t in tasks.groups[key]}
            manager = supervisors.get(ref_id)
            if ref_id not in supervisors or ref_id in eligible:
                tasks.sync(key, set())
            elif manager in eligible and (manager in previous or not previous.issubset(admins)):
                tasks.sync(key, {manager})
            else:
                tasks.sync(key, admins)
        elif kind == "UNFREEZE":
            if ref_id not in frozen:
                tasks.sync(key, set())
        elif kind in ("RETURN_DOC", "TRANSFER_ASSIGN"):
            if key not in live_events:
                tasks.sync(key, set())
        elif kind == "CLOSE_REMIND":
            tasks.sync(key, finance)
        elif kind in ("ERP_UNBOUND", "ERP_UNPOSTED"):
            tasks.sync(key, issuers if kind == "ERP_UNBOUND" else erp_viewers)
        elif kind == "SYNC_FAIL" and ref_type == "erpsync":
            tasks.sync(key, admins | erp_viewers)
        else:
            tasks.sync(key, admins)
    await tasks.apply(db)
    await _sync_supervision(db, users, eligible, sorted(reviewers))


def supervision_notice(task: Todo, owner: User | None, eligible: set[int], fallback: list[int]) -> dict | None:
    """新建与改派共用二级督办规则。保留原事件的消息开关，只通知，不授予办理权限。"""
    if task.state != "OPEN":
        return None
    manager = owner.manager_id if owner and owner.manager_id in eligible else next(
        (uid for uid in fallback if uid != task.user_id), None)
    if manager is None:
        return None
    return dict(
        user_id=manager, kind=task.kind, level=2, notice=True, parent_id=task.id,
        title=f"【二级】{owner.name if owner else task.user_id}：{task.title}"[:255],
        ref_type=task.ref_type, ref_id=task.ref_id,
    )


async def _sync_supervision(db, users, eligible, fallback):
    """只改派仍未读的督办，审批升级仍走原审批链。"""
    parent = aliased(Todo)
    rows = await db.execute(select(Todo, parent).join(parent, parent.id == Todo.parent_id).where(
        Todo.level == 2, Todo.state == "OPEN", Todo.kind != "APPROVE",
    ))
    by_id = {u.id: u for u in users}
    stale, create = [], []
    for child, task in rows:
        notice = supervision_notice(task, by_id.get(task.user_id), eligible, fallback)
        if notice is None:
            stale.append(child.id)
        elif child.user_id != notice["user_id"] or not child.is_notice:
            stale.append(child.id)
            create.append({**notice, "created_at": child.created_at})
    if stale:
        await close_todo_ids(db, stale)
        await add_todos_bulk(db, create)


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
        done += ["PROJECT_CLOSED", "RENEW_REMIND"]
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


"""领料申请、按岗/汇报链审核、专员接单锁定与退单流转。"""
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core import clock
from ....core.errors import BizError, forbid
from ....db.models import LedgerLine, Material, Project, ReqItem, Requisition, Todo, User
from ....platform.common import (
    D,
    add_months,
    add_todo,
    close_todo_ids,
    close_todos,
    dict_codes,
    new_no,
    notify,
    purge_todos,
)
from ....platform.hooks import cleanup_req_lines, emit_recon_refresh
from ....platform.policies import (
    default_approver,
    has_perm,
    is_admin,
    proxy_check,
    require_perm,
)
from ....platform.policies.approval import ApprovalRoster
from ....platform.policies.eligibility import is_clearing
from ....platform.queries import pending_issue_request_ids, req_issue_done

REQ_LOG_ACTIONS: dict[str, str] = {
    "CREATE": "提交申请",
    "EDIT": "修改申请",
    "RESUBMIT": "修改并重提",
    "APPROVE": "审核通过",
    "REJECT": "审核驳回",
    "RETURN": "领料专员退单",
    "CANCEL": "撤回申请",
    "ISSUE_CLAIM": "专员接单",
    "ISSUE_RELEASE": "释放接单",
    "REASSIGN": "审核改派",
    "ISSUE_HANDOVER": "接单交接",
    "BIND": "开单绑定",
    "UNBIND": "撤销绑定",
    "ADMIN_DELETE_LINE": "管理员删除领用行",
}

_STATUS_LABELS: dict[str, str] = {
    "PENDING": "待审核",
    "APPROVED": "已通过",
    "REJECTED": "已驳回",
    "RETURNED": "已退单",
    "CANCELLED": "已撤回",
}


async def add_log(
    db: AsyncSession,
    req: Requisition,
    action: str,
    op: User | None,
    note: str | None = None,
    snapshot: dict | None = None,
) -> dict:
    cur = list(req.logs or [])
    entry = {
        "id": (cur[-1]["id"] + 1) if cur else 1,
        "action": action,
        "operator_id": op.id if op else None,
        "note": (note or "").strip()[:500] or None,
        "snapshot": snapshot,
        "created_at": clock.now().isoformat(sep=" "),
    }
    req.logs = [*cur, entry]
    await db.flush()
    return entry


async def _validate_fields(db: AsyncSession, user: User, data: dict):
    if await is_clearing(db, user):
        raise BizError("使用人正在离职清零，不能新增或重提领料申请")
    if user.frozen:
        raise BizError(f"{user.name} 因超期未处理已被冻结新领用，请先联系直属上级解冻")
    project = await db.get(Project, int(data.get("project_id") or 0))
    if not project:
        raise BizError("请从项目档案中选择项目")
    if project.closed:
        raise BizError("该项目已结项，不能再领料")
    raw_cc = data.get("customer_code")
    customer_code = (str(raw_cc).strip() if raw_cc is not None else "") or None
    if customer_code and len(customer_code) > 32:
        raise BizError("客户代码不能超过 32 个字符")
    reason = data.get("reason_code")
    if reason not in await dict_codes(db, "REASON"):
        raise BizError("请选择领料原因")
    remark = (data.get("remark") or "").strip()
    if not remark:
        raise BizError("领料原因明细备注必填（R01 请写明实际做的验证明细）")
    raw_expected = data.get("expected_return")
    if not raw_expected:
        raise BizError("请选择预计归还日")
    try:
        expected = raw_expected if type(raw_expected) is date else date.fromisoformat(str(raw_expected).strip())
    except ValueError:
        raise BizError("预计归还日格式不正确")
    if expected < clock.today():
        raise BizError("预计归还日不能早于今天")
    long_cycle = bool(data.get("long_cycle"))
    months = None
    if long_cycle:
        months = int(data.get("long_cycle_months") or 0)
        if not 1 <= months <= 12:
            raise BizError("长周期预计周期为 1–12 个月")
        if expected > add_months(clock.today(), months):
            raise BizError("预计归还日不能超过长周期预计周期")
    items = data.get("items") or []
    if not items:
        raise BizError("至少填写一项物料")
    parsed_items: list[tuple[Material, object]] = []
    for it in items:
        m = await db.get(Material, int(it.get("material_id") or 0))
        if not m:
            raise BizError("物料只能扫码或从主档资料选择")
        if not m.active:
            raise BizError(f"物料 {m.code} 已在金蝶禁用，不能再申请")
        if it.get("qty") is None:
            raise BizError("数量必须大于 0")
        try:
            q = D(it.get("qty"))
        except Exception:
            raise BizError("数量格式不正确")
        if q <= 0:
            raise BizError("数量必须大于 0")
        parsed_items.append((m, q))
    return project, customer_code, reason, remark, expected, long_cycle, months, parsed_items


async def create(db: AsyncSession, op: User, data: dict) -> Requisition:
    require_perm(op, "req:create")
    user = op
    if data.get("user_id") and int(data["user_id"]) != op.id:
        # 申请人必须是使用人本人；替别人申请按代登留痕
        user = await db.get(User, int(data["user_id"]))
        if not user or not user.active:
            raise BizError("使用人不存在")
        proxy_check(db, op, user)
    project, customer_code, reason, remark, expected, long_cycle, months, parsed_items = await _validate_fields(db, user, data)
    approver = await default_approver(db, user)
    req = Requisition(
        no=await new_no(db, "REQ"),
        user_id=user.id,
        created_by=op.id,
        project_id=project.id,
        customer_code=customer_code,
        reason_code=reason,
        remark=remark,
        expected_return=expected,
        long_cycle=long_cycle,
        long_cycle_months=months,
        approver_id=approver.id,
    )
    for m, q in parsed_items:
        req.items.append(ReqItem(material_id=m.id, qty=q))
    db.add(req)
    await db.flush()
    log_note = f"代 {user.name} 提交" if op.id != user.id else None
    await add_log(
        db,
        req,
        "CREATE",
        op,
        note=log_note,
        snapshot={
            "project": project.code,
            "customer_code": customer_code,
            "items": [{"code": m.code, "qty": str(q)} for m, q in parsed_items],
        },
    )
    await _push_approval(db, req, approver.id)
    if op.id != user.id:
        await notify(db, user.id, f"{op.name} 代您提交了领料申请 {req.no}", "req", req.id)
    return req


def _targets(roster: ApprovalRoster, applicant_id: int, primary: int | None) -> dict[int, bool]:
    targets = {}
    if primary in roster.eligible:
        targets[primary] = False
        for agent in roster.delegates.get(primary, []):
            if agent != applicant_id:
                targets.setdefault(agent, True)
    for uid in roster.reviewers:
        targets.setdefault(uid, False)
    if applicant_id in roster.eligible and has_perm(roster.users[applicant_id], "req:approve"):
        targets.setdefault(applicant_id, False)
    return targets


async def approval_targets(db: AsyncSession, applicant_id: int, approver_id: int) -> dict[int, bool]:
    """首次派审和只读试算共用收件顺序，值标记是否以代理身份派单。"""
    return _targets(await ApprovalRoster.load(db), applicant_id, approver_id)


def _approval_title(req: Requisition, proxy: bool) -> str:
    return f"审核领料申请 {req.no}{'（长周期）' if req.long_cycle else ''}{'【代理】' if proxy else ''}"


async def _push_approval(db: AsyncSession, req: Requisition, approver_id: int) -> None:
    for uid, proxy in (await approval_targets(db, req.user_id, approver_id)).items():
        await add_todo(db, uid, "APPROVE", _approval_title(req, proxy), "req", req.id,
                       due_at=req.created_at + timedelta(hours=24), dedupe=True)


async def escalation_target(db: AsyncSession, req: Requisition) -> int | None:
    roster = await ApprovalRoster.load(db)
    primary = roster.primary(req.user_id)
    return roster.primary(primary, exclude=req.user_id) if primary else None


def current_capacity(roster: ApprovalRoster, op: User, req: Requisition) -> str | None:
    """已存主审和升级人只记录派单结果。办理资格随组织、代理及岗位实时变化。"""
    if op.id not in roster.eligible or op.clearance_only:
        return None
    if op.id != req.user_id:
        primary = roster.primary(req.user_id)
        if primary == op.id:
            return "SELF"
        if op.id in roster.delegates.get(primary, []):
            return "DELEGATE"
        if req.escalation == 2 and primary and op.id == roster.primary(primary, exclude=req.user_id):
            return "ESCALATED"
    if has_perm(op, "req:approve"):
        return "ADMIN" if is_admin(op) and "APPROVER" not in op.role_set else "ROLE"
    return None


async def approver_capacity(db: AsyncSession, op: User, req: Requisition) -> str | None:
    return current_capacity(await ApprovalRoster.load(db), op, req)


async def decide(db: AsyncSession, op: User, req: Requisition, approve: bool, note: str | None) -> Requisition:
    await db.refresh(req, with_for_update=True)
    if req.status != "PENDING":
        raise BizError("该申请已处理")
    if op.id == req.user_id and not has_perm(op, "req:approve"):
        raise forbid("不能审核自己的申请")
    roster = await ApprovalRoster.load(db)
    cap = current_capacity(roster, op, req)
    if not cap:
        raise forbid("您不是该申请的审核人")
    if not approve and not (note or "").strip():
        raise BizError("驳回请填写原因")
    await _refresh_reviewers(db, req, roster)
    req.status = "APPROVED" if approve else "REJECTED"
    req.decided_by, req.decided_as, req.decided_at, req.decision_note = op.id, cap, clock.now(), note
    req.returned_by, req.returned_at, req.return_note = None, None, None
    await close_todos(db, "req", req.id, ("APPROVE",))
    await add_log(db, req, "APPROVE" if approve else "REJECT", op, note=note, snapshot={"decided_as": cap})
    await notify(db, req.user_id, f"领料申请 {req.no} 已{'通过' if approve else '驳回'}", "req", req.id)
    if approve:
        await push_issue(db, req)
    return req


async def issue_done(db: AsyncSession, req: Requisition) -> bool:
    """开单已完成：申请不再是"审核通过"（已撤回 / 已退单等），或每项物料绑定的金蝶领料单合计已开够申请数量。"""
    return await req_issue_done(db, req)


def can_handle_issue(user: User) -> bool:
    return has_perm(user, "issue:claim") and has_perm(user, "issue:bind")


def claim_is_current(roster: ApprovalRoster, uid: int | None) -> bool:
    return uid in roster.eligible and can_handle_issue(roster.users[uid])


async def issue_claim_valid(db: AsyncSession, req: Requisition) -> bool:
    if not req.issue_claimed_by:
        return False
    owner = await db.get(User, req.issue_claimed_by)
    return bool(owner and owner.active and can_handle_issue(owner) and not await is_clearing(db, owner))


def issue_pool(roster: ApprovalRoster) -> list[int]:
    # 管理员保留接管能力，只有兼任执行岗或岗位无人值守才接收常规开单任务。
    keepers = [u.id for u in roster.users.values() if u.id in roster.eligible and can_handle_issue(u)
               and (not is_admin(u) or "KEEPER" in u.role_set)]
    return keepers or roster.admins


def _issue_targets(roster: ApprovalRoster, req: Requisition, pool: list[int]) -> dict[int, str]:
    recipients = pool
    title = f"待开单：领料申请 {req.no}"
    if req.issue_claimed_by:
        if claim_is_current(roster, req.issue_claimed_by):
            recipients = [req.issue_claimed_by]
        else:
            recipients = roster.admins
            title = f"待交接：原接单人已不具备办理资格，请核对金蝶开单后接管 {req.no}"
    return dict.fromkeys(recipients, title)


async def _sync_todos(
    db: AsyncSession, req: Requisition, kind: str, old: list[Todo],
    targets: dict[tuple[int, int], str], eligible: set[int],
) -> None:
    """增量改派，保留仍有效的待办和原截止时间。关闭旧待办时触发企微同步销项。"""
    kept_ids = set()
    stale = []
    for t in old:
        key = (t.user_id, t.level)
        if key in targets:
            t.title = targets.pop(key)
            kept_ids.add(t.id)
        elif kind == "ISSUE" and t.level > 1 and t.parent_id in kept_ids and t.user_id in eligible:
            continue
        else:
            stale.append(t.id)
    await close_todo_ids(db, stale)
    for (uid, level), title in targets.items():
        due = req.created_at + timedelta(hours=24) if kind == "APPROVE" and level == 1 else None
        await add_todo(db, uid, kind, title, "req", req.id, due_at=due, level=level)


def _open_tasks():
    return select(Todo).where(Todo.ref_type == "req", Todo.state == "OPEN").order_by(Todo.level, Todo.id)


async def push_issue(db: AsyncSession, req: Requisition) -> None:
    if await issue_done(db, req):
        return
    roster = await ApprovalRoster.load(db)
    old = list(await db.scalars(_open_tasks().where(Todo.ref_id == req.id, Todo.kind == "ISSUE")))
    targets = _issue_targets(roster, req, issue_pool(roster))
    await _sync_todos(db, req, "ISSUE", old, {(uid, 1): title for uid, title in targets.items()}, roster.eligible)


async def _refresh_reviewers(db: AsyncSession, req: Requisition, roster: ApprovalRoster) -> None:
    primary = roster.primary(req.user_id)
    up = roster.primary(primary, exclude=req.user_id) if primary and req.escalation == 2 else None
    if req.escalation == 2 and not up:
        req.escalation = 1  # 无接收人时保留催审记录，留给下一轮巡检重试。
    if (primary, up) != (req.approver_id, req.escalated_to_id):
        snapshot = {"previous_approver_id": req.approver_id, "previous_escalated_to_id": req.escalated_to_id,
                    "approver_id": primary, "escalated_to_id": up}
        req.approver_id, req.escalated_to_id = primary, up
        note = f"当前主审：{roster.users[primary].name}" if primary else "待配置有效上级或审核人"
        await add_log(db, req, "REASSIGN", None, note=note, snapshot=snapshot)


async def reconcile_assignments(db: AsyncSession) -> None:
    """只重新分派待审及未开齐的申请。已办历史和原接单锁均保留。"""
    await db.flush()
    stmt = select(Requisition).where(or_(
        Requisition.status == "PENDING",
        and_(Requisition.status == "APPROVED", Requisition.id.in_(pending_issue_request_ids())),
    )).order_by(Requisition.id).with_for_update().execution_options(populate_existing=True)
    reqs = list(await db.scalars(stmt))
    if not reqs:
        return
    roster = await ApprovalRoster.load(db)
    pool = issue_pool(roster)
    old = defaultdict(list)
    for t in await db.scalars(_open_tasks().where(Todo.kind.in_(("APPROVE", "ISSUE")))):
        old[t.ref_id, t.kind].append(t)
    for req in reqs:
        if req.status == "PENDING":
            await _refresh_reviewers(db, req, roster)
            targets = {(uid, 1): _approval_title(req, proxy)
                       for uid, proxy in _targets(roster, req.user_id, req.approver_id).items()}
            if req.escalated_to_id:
                targets[req.escalated_to_id, 2] = f"【升级】领料申请 {req.no} 超 24 小时未审核"
            await _sync_todos(db, req, "APPROVE", old[req.id, "APPROVE"], targets, roster.eligible)
        else:
            targets = {(uid, 1): title for uid, title in _issue_targets(roster, req, pool).items()}
            await _sync_todos(db, req, "ISSUE", old[req.id, "ISSUE"], targets, roster.eligible)
    await db.flush()


async def close_issue_if_done(db: AsyncSession, req: Requisition) -> None:
    if await issue_done(db, req):
        await close_todos(db, "req", req.id, ("ISSUE",))


async def has_lines(db: AsyncSession, req: Requisition) -> bool:
    """申请是否已生成领用行（已开单）。已有领用行的申请不能修改、退单或删除。"""
    return await db.scalar(select(LedgerLine.id).where(LedgerLine.requisition_id == req.id).limit(1)) is not None


def passed_first_node(req: Requisition) -> bool:
    """申请是否已通过第一个审核节点（已通过、已退单，或流转历史中已有审核通过记录）。"""
    if req.status in ("APPROVED", "RETURNED"):
        return True
    if req.decided_by is not None and req.status != "REJECTED":
        return True
    return any(isinstance(lg, dict) and lg.get("action") == "APPROVE" for lg in (req.logs or []))


def can_manage(op: User, req: Requisition) -> bool:
    """本人、代申请人或系统管理员。"""
    if op.clearance_only:
        return op.id == req.user_id
    return has_perm(op, "req:manage_own") and (op.id in (req.user_id, req.created_by) or is_admin(op))


async def can_edit(db: AsyncSession, op: User, req: Requisition) -> bool:
    """已审核通过的申请禁止全员（含管理员）直接修改；需由领料专员退单打回（RETURNED）后方可修改重提。"""
    return not op.clearance_only and can_manage(op, req) and req.status != "APPROVED" and not await has_lines(db, req)


async def on_line_deleted(
    db: AsyncSession,
    req_id: int | None,
    op: User,
    line_codes: list[str],
    reason: str = "",
) -> None:
    """管理员直接删除领用台账行后，若所属领料申请仍在，向其流转记录留痕。"""
    if not req_id or not line_codes:
        return
    req = await db.get(Requisition, req_id)
    if not req:
        return
    codes_txt = "、".join(line_codes[:5]) + (f" 等共 {len(line_codes)} 行" if len(line_codes) > 5 else "")
    note_txt = (reason or "").strip()
    note = f"管理员强制删除领用行 {codes_txt}" + (f"（原因：{note_txt}）" if note_txt else "")
    await add_log(db, req, "ADMIN_DELETE_LINE", op, note=note, snapshot={"line_codes": line_codes})


async def can_delete(db: AsyncSession, op: User, req: Requisition) -> bool:
    """系统管理员可删除流程中任意状态的领料申请（含已审核、已接单、已开单、已签收与已结案）；
    普通申请人/代申请人仅可删除本人待审核及撤回、驳回、退单回到提交申请节点且未开单的申请。"""
    if is_admin(op):
        return True
    return not op.clearance_only and can_manage(op, req) and req.status != "APPROVED" and not await has_lines(db, req)


async def can_claim_issue(db: AsyncSession, op: User, req: Requisition) -> bool:
    if req.status != "APPROVED" or await issue_done(db, req):
        return False
    if not can_handle_issue(op):
        return False
    return not req.issue_claimed_by or (req.issue_claimed_by != op.id and is_admin(op))


async def can_release_issue(db: AsyncSession, op: User, req: Requisition) -> bool:
    if req.status != "APPROVED" or not req.issue_claimed_by or await issue_done(db, req):
        return False
    return (has_perm(op, "issue:claim") and (req.issue_claimed_by == op.id or is_admin(op))
            and await issue_claim_valid(db, req))


async def can_bind_issue(db: AsyncSession, op: User, req: Requisition) -> bool:
    """只有当前已接单人本人（且具备开单绑定权限）可执行手工绑定。"""
    if req.status != "APPROVED" or await issue_done(db, req):
        return False
    return has_perm(op, "issue:bind") and req.issue_claimed_by == op.id and await issue_claim_valid(db, req)


async def can_return_req(db: AsyncSession, op: User, req: Requisition) -> bool:
    if req.status != "APPROVED" or await has_lines(db, req):
        return False
    if not has_perm(op, "issue:return_req"):
        return False
    if req.issue_claimed_by and not await issue_claim_valid(db, req):
        return False
    if req.issue_claimed_by and req.issue_claimed_by != op.id and not is_admin(op):
        return False
    return True


_HANDOVER_REQUIRED = "原接单人已不具备办理资格，请由系统管理员核对金蝶开单与剩余数量后接管"


async def claim_issue(
    db: AsyncSession, op: User, req: Requisition, *, checked_claimant_id: int | None = None,
) -> Requisition:
    """领料执行岗接单锁定待开单申请，防止多名领料专员重复在金蝶开单，同时防止开单途中被误改/误删。
    接单成功后关闭其他领料对账员的重复「待开单」待办，避免误导。"""
    require_perm(op, "issue:claim")
    require_perm(op, "issue:bind")
    await db.refresh(req, with_for_update=True)
    if req.status != "APPROVED":
        raise BizError("只能接单已审核通过的领料申请")
    if await issue_done(db, req):
        raise BizError("该申请已全部开单，无需接单")
    previous = req.issue_claimed_by
    if checked_claimant_id is not None and previous not in (op.id, checked_claimant_id):
        raise BizError("接单人已变化，请刷新并重新核对")
    invalid = bool(previous and not await issue_claim_valid(db, req))
    if invalid and (not is_admin(op) or checked_claimant_id != previous):
        raise BizError(_HANDOVER_REQUIRED)
    if req.issue_claimed_by == op.id:
        await close_todos(db, "req", req.id, ("ISSUE",), exclude_user_id=op.id)
        return req
    if req.issue_claimed_by and req.issue_claimed_by != op.id and not is_admin(op):
        claimer = await db.get(User, req.issue_claimed_by)
        raise BizError(f"该申请已由 {claimer.name if claimer else '其他专员'} 接单锁定，请联系其释放接单")
    req.issue_claimed_by = op.id
    req.issue_claimed_at = clock.now()
    await db.flush()
    await push_issue(db, req)
    if invalid:
        await add_log(db, req, "ISSUE_HANDOVER", op, note="已核对金蝶开单和剩余数量，接管原接单人的申请",
                      snapshot={"previous_claimant_id": previous, "checked_by": op.id})
    else:
        await add_log(db, req, "ISSUE_CLAIM", op, note="接管申请" if previous else "已接单，准备开单",
                      snapshot={"previous_claimant_id": previous} if previous else None)
    return req


async def release_issue(db: AsyncSession, op: User, req: Requisition) -> Requisition:
    """释放待开单申请的接单锁定，交回领料执行岗任务池并恢复全体领料对账员「待开单」待办。"""
    require_perm(op, "issue:claim")
    await db.refresh(req, with_for_update=True)
    if not req.issue_claimed_by:
        raise BizError("该申请当前未被接单")
    if req.issue_claimed_by != op.id and not is_admin(op):
        raise forbid("只有当前接单人或系统管理员可释放接单")
    if not await issue_claim_valid(db, req):
        raise BizError(_HANDOVER_REQUIRED)
    if req.status != "APPROVED" or await issue_done(db, req):
        raise BizError("仅可释放尚未开齐的申请")
    req.issue_claimed_by = None
    req.issue_claimed_at = None
    await add_log(db, req, "ISSUE_RELEASE", op, note="释放接单，交回待开单队列")
    if req.status == "APPROVED":
        await push_issue(db, req)
    return req


async def return_to_applicant(db: AsyncSession, op: User, req: Requisition, reason: str) -> Requisition:
    """领料执行岗退单：将已审核通过但无法开单（如缺料、料号停用、项目/数量有误）的申请打回申请人修改重提。"""
    require_perm(op, "issue:return_req")
    await db.refresh(req, with_for_update=True)
    if req.status != "APPROVED":
        raise BizError("只能对已审核通过的申请执行退单")
    if await has_lines(db, req):
        raise BizError("该申请已生成领用行（已开单），不能退单；如需退回未签收错绑请先撤销绑定")
    if req.issue_claimed_by and not await issue_claim_valid(db, req):
        raise BizError(_HANDOVER_REQUIRED)
    if req.issue_claimed_by and req.issue_claimed_by != op.id and not is_admin(op):
        claimer = await db.get(User, req.issue_claimed_by)
        raise BizError(f"该申请已由 {claimer.name if claimer else '其他专员'} 接单处理中，请先联系其释放接单")
    note = (reason or "").strip()
    if not note:
        raise BizError("退单必须填写原因")
    req.status = "RETURNED"
    req.returned_by = op.id
    req.returned_at = clock.now()
    req.return_note = note
    req.issue_claimed_by = None
    req.issue_claimed_at = None
    await close_todos(db, "req", req.id, ("ISSUE",))
    await add_log(db, req, "RETURN", op, note=note)
    msg = f"领料申请 {req.no} 已被领料专员退单（{note}），请修改后重提或删除"
    await notify(db, req.user_id, msg, "req", req.id)
    if req.created_by != req.user_id:
        await notify(db, req.created_by, msg, "req", req.id)
    return req


async def update(db: AsyncSession, op: User, req: Requisition, data: dict) -> Requisition:
    """修改未开单且非已通过状态的领料申请；已驳回 / 已退单 / 已撤回修改后重新进入待审核。
    已审核通过的申请禁止全员（含管理员）直接修改，须由领料专员退单打回后再修改重提。"""
    require_perm(op, "req:manage_own")
    await db.refresh(req, with_for_update=True)
    if not can_manage(op, req):
        raise forbid("无权修改该申请")
    if await has_lines(db, req):
        raise BizError("该申请已生成领用行（已开单），不能修改")
    if req.status == "APPROVED":
        raise BizError("该申请已通过审核，不能直接修改；如需改动请联系领料专员退单打回后再修改重提")
    user = await db.get(User, req.user_id)
    if not user or not user.active:
        raise BizError("使用人不存在或已停用")
    project, customer_code, reason, remark, expected, long_cycle, months, parsed_items = await _validate_fields(db, user, data)
    prev_status, prev_approver_id, prev_long_cycle = req.status, req.approver_id, req.long_cycle
    prev_note = req.return_note if prev_status == "RETURNED" else req.decision_note

    req.project_id = project.id
    req.customer_code = customer_code
    req.reason_code = reason
    req.remark = remark
    req.expected_return = expected
    req.long_cycle = long_cycle
    req.long_cycle_months = months
    req.items.clear()
    await db.flush()
    for m, q in parsed_items:
        req.items.append(ReqItem(material_id=m.id, qty=q))

    approver = await default_approver(db, user)
    snap = {
        "project": project.code,
        "customer_code": customer_code,
        "items": [{"code": m.code, "qty": str(q)} for m, q in parsed_items],
    }
    if prev_status != "PENDING":
        # 已驳回 / 已退单 / 已撤回：修改后重置审核状态并重新计时，不能绕过审核
        await close_todos(db, "req", req.id, ("APPROVE", "ISSUE"))
        req.status = "PENDING"
        req.approver_id = approver.id
        req.escalated_to_id = None
        req.escalation = 0
        req.decided_by = None
        req.decided_as = None
        req.decided_at = None
        req.decision_note = None
        req.returned_by = None
        req.returned_at = None
        req.return_note = None
        req.issue_claimed_by = None
        req.issue_claimed_at = None
        req.created_at = clock.now()
        await db.flush()
        status_zh = _STATUS_LABELS.get(prev_status, prev_status)
        resub_note = f"由「{status_zh}」修改并重提" + (f"（原意见：{prev_note}）" if prev_note else "")
        await add_log(db, req, "RESUBMIT", op, note=resub_note, snapshot=snap)
        await _push_approval(db, req, approver.id)
        if op.id != req.user_id:
            await notify(db, req.user_id, f"{op.name} 修改并重新提交了领料申请 {req.no}", "req", req.id)
    else:
        req.issue_claimed_by = None
        req.issue_claimed_at = None
        await add_log(db, req, "EDIT", op, note="修改待审核申请内容", snapshot=snap)
        if approver.id != prev_approver_id:
            await close_todos(db, "req", req.id, ("APPROVE",))
            req.approver_id = approver.id
            req.escalated_to_id = None
            req.escalation = 0
            await db.flush()
            await _push_approval(db, req, approver.id)
        elif long_cycle != prev_long_cycle:
            base_title = f"审核领料申请 {req.no}{'（长周期）' if req.long_cycle else ''}"
            for t in (
                await db.scalars(
                    select(Todo).where(
                        Todo.ref_type == "req", Todo.ref_id == req.id, Todo.kind == "APPROVE", Todo.state == "OPEN"
                    )
                )
            ).all():
                if t.level == 1:
                    suffix = "【代理】" if (t.title or "").endswith("【代理】") else ""
                    t.title = base_title + suffix
        if op.id != req.user_id:
            await notify(db, req.user_id, f"{op.name} 修改了领料申请 {req.no}", "req", req.id)
    await db.flush()
    return req


async def delete(db: AsyncSession, op: User, req: Requisition, *, refresh_recon: bool = True) -> dict:
    """删除领料申请并清理关联待办与流转记录：
    - 系统管理员：可删除流程中任意状态的申请（含已审核、已接单、已开单、已签收/结案），
      自动级联清理其领用台账行（含拆分子行）、物料码、流转事件、退库分摊及关联待办，
      保留金蝶只读单据镜像并释放原绑定与分摊，自动刷新对账状态；
    - 普通申请人/代申请人：仅可删除未开单且非已通过状态的申请（待审核、已撤回、已驳回、已退单），
      已审核通过的申请须先由领料对账员退单打回（RETURNED）后方可删除。"""
    await db.refresh(req, with_for_update=True)
    if op.clearance_only or not can_manage(op, req):
        raise forbid("无权删除该申请")
    line_stats = {"deleted_lines": 0, "deleted_events": 0, "deleted_allocs": 0}
    if not is_admin(op):
        if await has_lines(db, req):
            raise BizError("该申请已生成领用行（已开单），不能删除")
        if req.status == "APPROVED":
            raise BizError("该申请已通过审核，不能直接删除；如需删除请联系领料对账员退单打回后再操作")
    else:
        line_stats = await cleanup_req_lines(db, req.id)
    await close_todos(db, "req", req.id)
    await purge_todos(db, "req", req.id)
    await db.delete(req)
    await db.flush()
    if refresh_recon and line_stats.get("deleted_lines", 0) > 0:
        await emit_recon_refresh(db)
    return line_stats


async def can_cancel(db: AsyncSession, op: User, req: Requisition) -> bool:
    """待审核（含首次提交与退单重提）且未开单的申请可撤回；已审核通过的申请不可直接撤回。"""
    return req.status == "PENDING" and can_manage(op, req) and not await has_lines(db, req)


async def cancel(db: AsyncSession, op: User, req: Requisition) -> None:
    await db.refresh(req, with_for_update=True)
    if not can_manage(op, req) and not has_perm(op, "issue:return_req"):
        raise forbid()
    if req.status == "APPROVED":
        raise BizError("该申请已通过审核，不能直接撤回；如需退回请由领料对账员执行退单打回")
    if req.status != "PENDING":
        raise BizError("仅待审核状态的申请可撤回")
    if await has_lines(db, req):
        raise BizError("该申请已生成领用行（已开单），不能撤回")
    if not can_manage(op, req):
        raise forbid()
    req.status = "CANCELLED"
    req.issue_claimed_by = None
    req.issue_claimed_at = None
    await close_todos(db, "req", req.id)
    await add_log(db, req, "CANCEL", op, note="撤回申请")

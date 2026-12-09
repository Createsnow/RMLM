"""领料申请、按岗/汇报链审核、专员接单锁定与退单流转。"""
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..errors import BizError, forbid
from ..models import LedgerLine, Material, MaterialCode, Project, ReqItem, Requisition, Todo, User
from ..perms import (
    active_delegates,
    admin_bypasses_sod,
    default_approver,
    has_perm,
    is_admin,
    proxy_check,
    require_perm,
)
from . import wms
from .common import (
    D,
    add_months,
    add_todo,
    close_todos,
    dict_codes,
    new_code,
    new_line_no,
    new_no,
    notify,
    users_with_role,
)
from .queries import req_issue_done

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
    "BIND": "开单绑定",
    "UNBIND": "撤销绑定",
}

_STATUS_LABELS: dict[str, str] = {
    "PENDING": "待审核",
    "APPROVED": "已通过",
    "REJECTED": "已驳回",
    "RETURNED": "已退单",
    "CANCELLED": "已撤回",
}


def add_log(
    db: Session,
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
    db.flush()
    return entry


def _validate_fields(db: Session, user: User, data: dict):
    if user.frozen:
        raise BizError(f"{user.name} 因超期未处理已被冻结新领用，请先联系直属上级解冻")
    project = db.get(Project, int(data.get("project_id") or 0))
    if not project:
        raise BizError("请从项目档案中选择项目")
    if project.closed:
        raise BizError("该项目已结项，不能再领料")
    raw_cc = data.get("customer_code")
    customer_code = (str(raw_cc).strip() if raw_cc is not None else "") or None
    if customer_code and len(customer_code) > 32:
        raise BizError("客户代码不能超过 32 个字符")
    reason = data.get("reason_code")
    if reason not in dict_codes(db, "REASON"):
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
        m = db.get(Material, int(it.get("material_id") or 0))
        if not m:
            raise BizError("物料只能扫码或从基础资料选择")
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


def create(db: Session, op: User, data: dict) -> Requisition:
    user = op
    if data.get("user_id") and int(data["user_id"]) != op.id:
        # 申请人必须是使用人本人；替别人申请按代登留痕
        user = db.get(User, int(data["user_id"]))
        if not user or not user.active:
            raise BizError("使用人不存在")
        proxy_check(db, op, user)
    project, customer_code, reason, remark, expected, long_cycle, months, parsed_items = _validate_fields(db, user, data)
    approver = default_approver(db, user)
    req = Requisition(
        no=new_no(db, "REQ"),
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
    db.flush()
    log_note = f"代 {user.name} 提交" if op.id != user.id else None
    add_log(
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
    _push_approval(db, req, approver.id)
    if op.id != user.id:
        notify(db, user.id, f"{op.name} 代您提交了领料申请 {req.no}", "req", req.id)
    return req


def _push_approval(db: Session, req: Requisition, approver_id: int) -> None:
    title = f"审核领料申请 {req.no}{'（长周期）' if req.long_cycle else ''}"
    pushed: set[int] = set()
    add_todo(db, approver_id, "APPROVE", title, "req", req.id, due_hours=24, dedupe=True)
    pushed.add(approver_id)
    for agent in active_delegates(db, approver_id):
        if agent != req.user_id and agent not in pushed:
            add_todo(db, agent, "APPROVE", title + "【代理】", "req", req.id, due_hours=24, dedupe=True)
            pushed.add(agent)
    # 静态审核员岗（按岗派单，不写死具体人；任一人审完即自动关闭同岗所有待办）
    for ap in users_with_role(db, "APPROVER"):
        if ap.id != req.user_id and ap.id not in pushed:
            add_todo(db, ap.id, "APPROVE", title, "req", req.id, due_hours=24, dedupe=True)
            pushed.add(ap.id)


def approver_capacity(db: Session, op: User, req: Requisition) -> str | None:
    if op.id == req.user_id:
        return "ADMIN" if admin_bypasses_sod(op) else None
    if op.id == req.approver_id:
        return "SELF"
    if op.id in active_delegates(db, req.approver_id):
        return "DELEGATE"
    if req.escalated_to_id and op.id == req.escalated_to_id:
        return "ESCALATED"
    if "APPROVER" in op.role_set:
        return "ROLE"
    if is_admin(op):
        return "ADMIN"
    return None


def decide(db: Session, op: User, req: Requisition, approve: bool, note: str | None) -> Requisition:
    if req.status != "PENDING":
        raise BizError("该申请已处理")
    if op.id == req.user_id and not admin_bypasses_sod(op):
        raise forbid("不能审核自己的申请")
    cap = approver_capacity(db, op, req)
    if not cap:
        raise forbid("您不是该申请的审核人")
    if not approve and not (note or "").strip():
        raise BizError("驳回请填写原因")
    req.status = "APPROVED" if approve else "REJECTED"
    req.decided_by, req.decided_as, req.decided_at, req.decision_note = op.id, cap, clock.now(), note
    req.returned_by, req.returned_at, req.return_note = None, None, None
    close_todos(db, "req", req.id, ("APPROVE",))
    add_log(db, req, "APPROVE" if approve else "REJECT", op, note=note, snapshot={"decided_as": cap})
    notify(db, req.user_id, f"领料申请 {req.no} 已{'通过' if approve else '驳回'}", "req", req.id)
    if approve:
        push_issue(db, req)
    return req


def issue_done(db: Session, req: Requisition) -> bool:
    """开单已完成：申请不再是"审核通过"（已撤回 / 已退单等），或每项物料绑定的金蝶领料单合计已开够申请数量。"""
    return req_issue_done(db, req)


def push_issue(db: Session, req: Requisition) -> None:
    """蓝图 3.1 ②：审核通过即给领料专员岗派"待开单"待办；开够申请数量（自动或手工绑定金蝶单）后自动关闭。"""
    if issue_done(db, req):
        return
    for k in users_with_role(db, "KEEPER"):
        add_todo(db, k.id, "ISSUE", f"待开单：领料申请 {req.no}", "req", req.id, dedupe=True)


def close_issue_if_done(db: Session, req: Requisition) -> None:
    if issue_done(db, req):
        close_todos(db, "req", req.id, ("ISSUE",))


def has_lines(db: Session, req: Requisition) -> bool:
    """申请是否已生成领用行（已开单）。已有领用行的申请不能修改、退单或删除。"""
    return db.scalar(select(LedgerLine.id).where(LedgerLine.requisition_id == req.id).limit(1)) is not None


def can_manage(op: User, req: Requisition) -> bool:
    """本人、代申请人或系统管理员。"""
    return op.id in (req.user_id, req.created_by) or is_admin(op)


def can_edit(db: Session, op: User, req: Requisition) -> bool:
    return can_manage(op, req) and not has_lines(db, req) and not req.issue_claimed_by


def can_delete(db: Session, op: User, req: Requisition) -> bool:
    return can_manage(op, req) and not has_lines(db, req) and not req.issue_claimed_by


def can_claim_issue(db: Session, op: User, req: Requisition) -> bool:
    if req.status != "APPROVED" or issue_done(db, req):
        return False
    if not has_perm(op, "issue:claim"):
        return False
    return not req.issue_claimed_by or (req.issue_claimed_by != op.id and is_admin(op))


def can_release_issue(db: Session, op: User, req: Requisition) -> bool:
    if req.status != "APPROVED" or not req.issue_claimed_by or issue_done(db, req):
        return False
    return has_perm(op, "issue:claim") and (req.issue_claimed_by == op.id or is_admin(op))


def can_return_req(db: Session, op: User, req: Requisition) -> bool:
    if req.status != "APPROVED" or has_lines(db, req):
        return False
    if not has_perm(op, "issue:return_req"):
        return False
    if req.issue_claimed_by and req.issue_claimed_by != op.id and not is_admin(op):
        return False
    return True


def claim_issue(db: Session, op: User, req: Requisition) -> Requisition:
    """领料执行岗接单锁定待开单申请，防止多名领料专员重复在金蝶开单，同时防止开单途中被误改/误删。"""
    require_perm(op, "issue:claim")
    if req.status != "APPROVED":
        raise BizError("只能接单已审核通过的领料申请")
    if issue_done(db, req):
        raise BizError("该申请已全部开单，无需接单")
    if req.issue_claimed_by and req.issue_claimed_by != op.id and not is_admin(op):
        claimer = db.get(User, req.issue_claimed_by)
        raise BizError(f"该申请已由 {claimer.name if claimer else '其他专员'} 接单处理中")
    req.issue_claimed_by = op.id
    req.issue_claimed_at = clock.now()
    add_log(db, req, "ISSUE_CLAIM", op, note="已接单，准备开单")
    return req


def release_issue(db: Session, op: User, req: Requisition) -> Requisition:
    """释放待开单申请的接单锁定，交回领料执行岗任务池。"""
    require_perm(op, "issue:claim")
    if not req.issue_claimed_by:
        raise BizError("该申请当前未被接单")
    if req.issue_claimed_by != op.id and not is_admin(op):
        raise forbid("只有当前接单人或系统管理员可释放接单")
    req.issue_claimed_by = None
    req.issue_claimed_at = None
    add_log(db, req, "ISSUE_RELEASE", op, note="释放接单，交回待开单队列")
    return req


def return_to_applicant(db: Session, op: User, req: Requisition, reason: str) -> Requisition:
    """领料执行岗退单：将已审核通过但无法开单（如缺料、料号停用、项目/数量有误）的申请打回申请人修改重提。"""
    require_perm(op, "issue:return_req")
    if req.status != "APPROVED":
        raise BizError("只能对已审核通过的申请执行退单")
    if has_lines(db, req):
        raise BizError("该申请已生成领用行（已开单），不能退单；如需退回未签收错绑请先撤销绑定")
    if req.issue_claimed_by and req.issue_claimed_by != op.id and not is_admin(op):
        claimer = db.get(User, req.issue_claimed_by)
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
    close_todos(db, "req", req.id, ("ISSUE",))
    add_log(db, req, "RETURN", op, note=note)
    msg = f"领料申请 {req.no} 已被领料专员退单（{note}），请修改后重提"
    notify(db, req.user_id, msg, "req", req.id)
    if req.created_by != req.user_id:
        notify(db, req.created_by, msg, "req", req.id)
    return req


def update(db: Session, op: User, req: Requisition, data: dict) -> Requisition:
    """修改未开单的领料申请；已通过（未开单）/ 已驳回 / 已退单 / 已撤回修改后重新进入待审核。"""
    if not can_manage(op, req):
        raise forbid("无权修改该申请")
    if has_lines(db, req):
        raise BizError("该申请已生成领用行（已开单），不能修改")
    if req.issue_claimed_by:
        claimer = db.get(User, req.issue_claimed_by)
        raise BizError(
            f"该申请已由领料专员 {claimer.name if claimer else ''} 接单开单中，如需修改请先联系其释放接单或退单"
        )
    user = db.get(User, req.user_id)
    if not user or not user.active:
        raise BizError("使用人不存在或已停用")
    project, customer_code, reason, remark, expected, long_cycle, months, parsed_items = _validate_fields(db, user, data)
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
    db.flush()
    for m, q in parsed_items:
        req.items.append(ReqItem(material_id=m.id, qty=q))

    approver = default_approver(db, user)
    snap = {
        "project": project.code,
        "customer_code": customer_code,
        "items": [{"code": m.code, "qty": str(q)} for m, q in parsed_items],
    }
    if prev_status != "PENDING":
        # 已通过（未开单）/ 已驳回 / 已退单 / 已撤回：修改后重置审核状态并重新计时，不能绕过审核
        close_todos(db, "req", req.id, ("APPROVE", "ISSUE"))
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
        db.flush()
        status_zh = _STATUS_LABELS.get(prev_status, prev_status)
        resub_note = f"由「{status_zh}」修改并重提" + (f"（原意见：{prev_note}）" if prev_note else "")
        add_log(db, req, "RESUBMIT", op, note=resub_note, snapshot=snap)
        _push_approval(db, req, approver.id)
        if op.id != req.user_id:
            notify(db, req.user_id, f"{op.name} 修改并重新提交了领料申请 {req.no}", "req", req.id)
    else:
        add_log(db, req, "EDIT", op, note="修改待审核申请内容", snapshot=snap)
        if approver.id != prev_approver_id:
            close_todos(db, "req", req.id, ("APPROVE",))
            req.approver_id = approver.id
            req.escalated_to_id = None
            req.escalation = 0
            db.flush()
            _push_approval(db, req, approver.id)
        elif long_cycle != prev_long_cycle:
            base_title = f"审核领料申请 {req.no}{'（长周期）' if req.long_cycle else ''}"
            for t in db.scalars(
                select(Todo).where(
                    Todo.ref_type == "req", Todo.ref_id == req.id, Todo.kind == "APPROVE", Todo.state == "OPEN"
                )
            ):
                if t.level == 1:
                    suffix = "【代理】" if (t.title or "").endswith("【代理】") else ""
                    t.title = base_title + suffix
        if op.id != req.user_id:
            notify(db, req.user_id, f"{op.name} 修改了领料申请 {req.no}", "req", req.id)
    db.flush()
    return req


def delete(db: Session, op: User, req: Requisition) -> None:
    """删除未开单且未被接单锁定的领料申请，并清理关联待办、通知与流转记录。"""
    if not can_manage(op, req):
        raise forbid("无权删除该申请")
    if has_lines(db, req):
        raise BizError("该申请已生成领用行（已开单），不能删除")
    if req.issue_claimed_by:
        claimer = db.get(User, req.issue_claimed_by)
        raise BizError(
            f"该申请已由领料专员 {claimer.name if claimer else ''} 接单开单中，如需删除请先联系其释放接单或退单"
        )
    close_todos(db, "req", req.id)
    for t in list(db.scalars(select(Todo).where(Todo.ref_type == "req", Todo.ref_id == req.id))):
        if t.wecom_todo_id and t.wecom_todo_state == "CLOSING":
            # 保留等待后台向企微销项的待办记录，仅解除对已删申请的引用
            t.ref_type = None
            t.ref_id = None
        else:
            db.delete(t)
    db.delete(req)
    db.flush()


def can_cancel(db: Session, op: User, req: Requisition) -> bool:
    if req.status == "PENDING":
        return op.id in (req.user_id, req.created_by) or is_admin(op)
    if req.status == "APPROVED" and not issue_done(db, req):
        # 审核通过、还没开够的申请：本人、代申请人、领料专员、管理员可撤回剩余未开单部分（离职 / 调岗前清理用）
        return op.id in (req.user_id, req.created_by) or has_perm(op, "issue:return_req")
    return False


def cancel(db: Session, op: User, req: Requisition) -> None:
    if req.status not in ("PENDING", "APPROVED"):
        raise BizError("只能撤回待审核或审核通过、还没开够单的申请")
    if req.status == "APPROVED" and issue_done(db, req):
        raise BizError("该申请已全部开单，不能撤回")
    if not can_cancel(db, op, req):
        raise forbid()
    part = req.status == "APPROVED" and has_lines(db, req)
    # 审核通过、部分已开单的：已生成的领用行照常使用，只是剩余数量不再开单（之后的金蝶单不会再自动绑定）
    req.status = "CANCELLED"
    req.issue_claimed_by = None
    req.issue_claimed_at = None
    close_todos(db, "req", req.id)
    add_log(db, req, "CANCEL", op, note="撤回剩余未开单部分" if part else "撤回申请")


def _new_line(db: Session, op: User | None, req: Requisition, item: ReqItem, qty, erp_line) -> LedgerLine:
    """生成领用行。op 为空表示系统按金蝶单据自动生成（没有经手的领料专员）。"""
    m = db.get(Material, item.material_id)
    price = erp_line.unit_price if erp_line is not None and erp_line.unit_price is not None else m.unit_price
    line = LedgerLine(
        code=new_line_no(db) if wms.enabled() else new_code(db),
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
    db.flush()
    line.root_id = line.id
    if not wms.enabled():  # 接了仓储：签收时扫仓储条码再建码
        db.add(MaterialCode(code=line.code, line_id=line.id, layer=1, qty_init=D(qty), source="RM"))
    db.flush()
    return line

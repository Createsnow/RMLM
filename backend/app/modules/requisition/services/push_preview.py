"""按实际申请的使用人及当前组织关系试算各环节，不创建待办或调用企微。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....db.models import Requisition, Todo, User
from ....platform.common import users_with_role
from ....platform.policies.approval import ApprovalRoster
from ....platform.wecom.client import is_single_userid
from .requisition import _targets, claim_is_current, issue_done, issue_pool


async def preview_flow(db: AsyncSession, no: str) -> dict:
    stmt = select(Requisition)
    if no.strip():
        stmt = stmt.where(Requisition.no == no.strip())
    req = await db.scalar(stmt.order_by(Requisition.id.desc()).limit(1))
    if req is None:
        return {"rows": [], "reason": "未找到该申请，请核对完整申请号" if no.strip() else "暂无领料申请，可在全事件策略总览查看收件规则"}
    applicant = await db.get(User, req.user_id)
    roster = await ApprovalRoster.load(db)
    if not applicant or applicant.id not in roster.eligible:
        return {"no": req.no, "rows": [], "reason": "此申请的使用人已停用或正在清零，请换一张申请试算"}
    owner = roster.primary(applicant.id)
    if not owner:
        return {"no": req.no, "rows": [], "reason": "找不到有效上级或审核人"}
    reviewers = _targets(roster, applicant.id, owner)
    keepers = [roster.users[uid] for uid in issue_pool(roster)]
    heads = await users_with_role(db, "APPROVER")
    escalations = heads or await users_with_role(db, "ADMIN")
    managers = [k.manager_id if k.manager_id in roster.eligible else
                next((u.id for u in escalations if u.id != k.id), None) for k in keepers]
    up = roster.primary(owner, exclude=applicant.id)
    steps = [
        ("提交或重提", "主审、有效代理及全体审核岗，换主审时也重新派审", "APPROVE", list(reviewers), False),
        ("本人修改备注", "待审且主审未变，保留原待办", "", [], False),
        ("代改申请", "待审且主审未变时仅告知使用人，代提交或重提另派审", "PROXY_ACTION", [applicant.id], False),
        ("待审满 4 小时", "主审和有效代理", "APPROVE_REMIND_4H",
         [owner, *roster.delegates.get(owner, [])], False),
        ("待审满 24 小时", "主审的上一级或兜底审核人", "APPROVE", [up], True),
        ("通过或驳回", "告知使用人审核结果", "REQ_DECIDE", [applicant.id], False),
        ("通过后待开单", "未接单通知全体领料对账员，无人时通知系统管理员", "ISSUE", [k.id for k in keepers], False),
        ("接单", "关闭其他人的待开单", "", [], False),
    ]
    if req.issue_claimed_by and not await issue_done(db, req) and not claim_is_current(roster, req.issue_claimed_by):
        steps.append(("待交接", "暂停自动配单，通知系统管理员核对金蝶开单并接管", "ISSUE", roster.admins, False))
    elif req.issue_claimed_by and not await issue_done(db, req):
        assigned = set(await db.scalars(select(Todo.user_id).where(
            Todo.kind == "ISSUE", Todo.ref_type == "req", Todo.ref_id == req.id, Todo.state == "OPEN",
        )))
        steps.append(("释放接单", "按本单当前状态，只补派给没有待开单的领料对账员", "ISSUE",
                      [k.id for k in keepers if k.id not in assigned], False))
    steps.extend([
        ("待开单满 48 小时", "各责任人的有效上级，无上级时由审核岗或系统管理员督办", "ISSUE", managers, True),
        ("待开单满 3 天", "全体审核岗，无审核岗时通知管理员", "ISSUE",
         [u.id for u in escalations] if keepers else [], True),
    ])
    ids = {uid for *_, targets, _esc in steps for uid in targets if uid}
    users = {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(ids)))).all()}
    rows = []
    for label, rule, kind, targets, esc in steps:
        people = [users[i] for i in dict.fromkeys(targets) if i in users and users[i].active]
        linked = {u.id: u.name for u in people if is_single_userid(u.wecom_userid)}
        # 4 小时通知按代理记录逐条创建。重叠委托可能对应同一人多张卡。
        cards = sum(i in linked for i in targets) if kind == "APPROVE_REMIND_4H" else len(linked)
        rows.append({
            "label": label, "rule": rule, "kind": kind, "escalation": esc,
            "linked": list(linked.values()), "card_count": cards,
            "unlinked": [u.name for u in people if u.id not in linked],
        })
    return {"no": req.no, "applicant": applicant.name, "rows": rows}

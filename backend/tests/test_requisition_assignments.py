"""人岗变动、接单交接和重复决议。只使用独立 SQLite 内存库。"""
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.errors import BizError
from app.db.models import Delegate, DictItem, ErpDoc, ErpLine, Material, Project, ReqItem, Requisition, Todo, User
from app.db.schema import ensure_schema_async
from app.modules.erp.services import erp
from app.modules.ops.routes import _syncable_wecom_todos
from app.modules.ops.services.jobs import _approvals
from app.modules.requisition import routes
from app.modules.requisition.serializers import req_out
from app.modules.requisition.services import requisition as svc
from app.modules.requisition.services.push_preview import preview_flow
from app.platform.common import PENDING_KEY, kv_set


@pytest_asyncio.fixture
async def records():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await ensure_schema_async(engine)
        async with AsyncSession(engine, autoflush=False, expire_on_commit=False) as db:
            people = {i: User(id=i, name=f"岗位测试{i}", username=f"test{i}", roles="USER", password_hash="-")
                      for i in range(1, 11)}
            people[1].manager_id, people[2].manager_id, people[3].manager_id = 2, 4, 5
            people[7].roles = "USER,APPROVER"
            people[8].roles = people[9].roles = "USER,KEEPER"
            people[10].roles = "USER,ADMIN"
            req = Requisition(id=1, no="REQ-20261212-0001", user_id=1, created_by=1, approver_id=2,
                              project_id=1, reason_code="R01", remark="换岗", expected_return=clock.today(),
                              items=[ReqItem(material_id=1, qty=10)])
            db.add_all([*people.values(), req, Project(id=1, code="P", name="换岗"),
                        Material(id=1, code="X", name="物料", unit="件")])
            await db.flush()
            yield db, people, req
    finally:
        await engine.dispose()


async def _open(db, kind):
    return list(await db.scalars(select(Todo).where(Todo.kind == kind, Todo.state == "OPEN").order_by(Todo.id)))


@pytest.mark.asyncio
async def test_move_manager_delegate_and_escalation(records):
    db, people, req = records
    req.escalation, req.escalated_to_id = 2, 4
    await svc.reconcile_assignments(db)
    old = await _open(db, "APPROVE")
    assert {t.user_id for t in old} == {2, 4}
    old_due = next(t.due_at for t in old if t.user_id == 2)
    assert await _syncable_wecom_todos(db, people[4], old) == old
    people[1].manager_id = 3
    people[6].manager_id = people[3].manager_id
    delegation = Delegate(principal_id=3, agent_id=6, start_at=clock.now() - timedelta(hours=1),
                          end_at=clock.now() + timedelta(hours=3))
    db.add(delegation)
    await db.flush()
    # 改派任务尚未执行时，服务端和列表先按实时组织判权。
    for uid in (1, 2, 3, 4, 10):
        assert not await _syncable_wecom_todos(db, people[uid], old)
    for uid in (2, 4):
        assert not await routes.list_reqs(scope="approve", user=people[uid], db=db)
        with pytest.raises(BizError):
            await routes.get_req(req.id, user=people[uid], db=db)
        with pytest.raises(BizError, match="审核人"):
            await svc.decide(db, people[uid], req, True, None)
    for uid in (3, 5, 6):
        visible = await routes.list_reqs(scope="approve", user=people[uid], db=db)
        assert visible[0]["can_approve"] and visible[0]["approver"] == people[3].name
    await svc.reconcile_assignments(db)
    await svc.reconcile_assignments(db)
    tasks = await _open(db, "APPROVE")
    assert sorted(t.user_id for t in tasks) == [3, 5, 6]
    assert {t.id for t in tasks}.isdisjoint(t.id for t in old)
    assert next(t for t in tasks if t.user_id == 3).due_at == old_due
    assert (req.approver_id, req.escalated_to_id) == (3, 5)
    assert len(req.logs) == 1 and req.logs[0]["snapshot"]["previous_approver_id"] == 2
    delegation.end_at = clock.now()
    await svc.reconcile_assignments(db)
    assert not await svc.approver_capacity(db, people[6], req)
    with pytest.raises(BizError):
        await routes.get_req(req.id, user=people[6], db=db)
    assert {t.user_id for t in await _open(db, "APPROVE")} == {3, 5}
    await svc.decide(db, people[5], req, True, None)
    assert req.decided_as == "ESCALATED" and not await _open(db, "APPROVE")
    people[1].manager_id = 2
    await svc.reconcile_assignments(db)
    assert req.approver_id == 3 and req.decided_by == 5


@pytest.mark.asyncio
async def test_pending_edit_keeps_deadline_and_reconciles_reviewers(records):
    db, people, req = records
    req.created_at = clock.now() - timedelta(hours=26)
    req.escalation, req.escalated_to_id = 2, 4
    people[6].manager_id = 4
    delegate = Delegate(principal_id=2, agent_id=6, start_at=clock.now() - timedelta(hours=3),
                        end_at=clock.now() + timedelta(hours=2))
    db.add_all([delegate, DictItem(dict_type="REASON", code="R01", name="工艺验证")])
    await svc.reconcile_assignments(db)
    initial = {t.user_id: t.id for t in await _open(db, "APPROVE")}
    assert initial.keys() == {2, 4, 6}
    delegate.end_at = clock.now()
    await db.flush()
    data = dict(project_id=1, reason_code="R01", remark="延长验证", expected_return=clock.today(),
                long_cycle=True, long_cycle_months=1, items=[dict(material_id=1, qty=1)])
    await svc.update(db, people[1], req, data)
    kept = await _open(db, "APPROVE")
    assert {t.user_id: t.id for t in kept} == {uid: initial[uid] for uid in (2, 4)}
    assert "长周期" in next(t.title for t in kept if t.user_id == 2)
    people[1].manager_id = 3
    await db.flush()
    await svc.update(db, people[1], req, data)
    current = await _open(db, "APPROVE")
    assert {(t.user_id, t.level) for t in current} == {(3, 1), (5, 2)}
    assert next(t.due_at for t in current if t.level == 1) == req.created_at + timedelta(hours=24)
    assert (req.approver_id, req.escalated_to_id, req.escalation) == (3, 5, 2)


@pytest.mark.asyncio
async def test_retire_global_reviewers_and_keep_admin_management_separate(records):
    db, people, req = records
    # 旧规则已派给全体审核岗的待办，在首次巡检之前也不能据此办理。
    db.add_all([Todo(user_id=uid, kind="APPROVE", title="旧审核待办", ref_type="req", ref_id=req.id,
                     due_at=req.created_at + timedelta(hours=24)) for uid in (2, 7)])
    await db.flush()
    original = next(t for t in await _open(db, "APPROVE") if t.user_id == 2)
    tasks = await _open(db, "APPROVE")
    assert await _syncable_wecom_todos(db, people[1], tasks) == [original]
    assert not await _syncable_wecom_todos(db, people[7], tasks)
    for uid in (7, 10):
        assert not await routes.list_reqs(scope="approve", user=people[uid], db=db)
        assert not (await routes.get_req(req.id, people[uid], db))["can_approve"]
        for accepted in (True, False):
            with pytest.raises(BizError) as err:
                await svc.decide(db, people[uid], req, accepted, "核对")
            assert err.value.status_code == 403
    with pytest.raises(BizError) as err:
        await routes.list_reqs(scope="manage", user=people[7], db=db)
    assert err.value.status_code == 403
    managed, = await routes.list_reqs(scope="manage", user=people[10], db=db)
    assert managed["can_delete"] and not managed["can_approve"]
    await svc.reconcile_assignments(db)
    assert [t.id for t in await _open(db, "APPROVE")] == [original.id]
    assert (await preview_flow(db, req.no))["rows"][0]["unlinked"] == [people[2].name]


@pytest.mark.asyncio
async def test_filter_before_approval_list_limit(records):
    db, people, req = records
    # 同一使用人最近 300 张单由直属主管代提。本人提交的旧单仍须出现在主管的待审列表。
    db.add_all(Requisition(no=f"REQ-PROXY-{i}", user_id=1, created_by=2, project_id=1, reason_code="R01",
                           remark="代申请", expected_return=clock.today()) for i in range(300))
    await db.flush()
    assigned, = await routes.list_reqs(scope="approve", user=people[2], db=db)
    assert assigned["id"] == req.id and assigned["can_approve"]
    assert len(await routes.list_reqs(scope="approve", user=people[4], db=db)) == 300
    assert len(await routes.list_reqs(scope="manage", user=people[10], db=db)) == 301


@pytest.mark.asyncio
async def test_exclude_creator_and_resubmitter_from_all_routes(records):
    db, people, req = records
    # 直属主管代申请。主管的上级负责主审，主管稍后即使获委托也不能审核。
    people[2].roles = "USER,ADMIN"
    req.created_by = 2
    req.created_at = clock.now() - timedelta(hours=25)
    db.add(Delegate(principal_id=4, agent_id=2, start_at=clock.now() - timedelta(hours=1),
                    end_at=clock.now() + timedelta(hours=1)))
    people[4].roles = "USER,ADMIN"
    people[4].manager_id = 10
    req.logs = [{"id": 1, "action": "RESUBMIT", "operator_id": 10}]
    await db.flush()
    await svc.reconcile_assignments(db)
    detail = await routes.get_req(req.id, people[4], db)
    assert detail["approver"] == people[4].name and detail["approval_delegates"] == []
    assert await _approvals(db) == {"remind": 1, "escalate": 1}
    assert req.escalated_to_id == 7
    assert {t.user_id for t in await _open(db, "APPROVE")} == {4, 7}
    assert [t.user_id for t in await _open(db, "NOTICE")] == [4]
    for uid in (1, 2, 10):
        assert not await routes.list_reqs(scope="approve", user=people[uid], db=db)
        with pytest.raises(BizError, match="不能审核自己"):
            await svc.decide(db, people[uid], req, True, None)


@pytest.mark.asyncio
async def test_self_fallback_requires_permission_and_resubmission_reassigns(records):
    db, people, req = records
    people[1].manager_id = None
    people[7].roles = "USER"
    people[10].active = False
    db.add(DictItem(dict_type="REASON", code="R01", name="工艺验证"))
    await svc.reconcile_assignments(db)
    assert req.approver_id is None and not await _open(db, "APPROVE")
    data = dict(project_id=1, reason_code="R01", remark="重提", expected_return=clock.today(),
                items=[dict(material_id=1, qty=1)])
    with pytest.raises(BizError, match="找不到审核人"):
        await svc.create(db, people[1], data)
    # 独立兜底人缺席时，只有取得审核权限的本人能办理，自己的代理人不会获得该权限。
    people[1].roles = "USER,APPROVER"
    people[1].manager_id = people[6].manager_id = 10
    db.add(Delegate(principal_id=1, agent_id=6, start_at=clock.now() - timedelta(hours=1),
                    end_at=clock.now() + timedelta(hours=1)))
    await db.flush()
    await svc.reconcile_assignments(db)
    assert req.approver_id == 1 and [t.user_id for t in await _open(db, "APPROVE")] == [1]
    assert await svc.approver_capacity(db, people[1], req) == "SELF_REVIEW"
    assert not await svc.approver_capacity(db, people[6], req)
    people[10].active = True
    await svc.reconcile_assignments(db)
    assert req.approver_id == 10
    assert [t.user_id for t in await _open(db, "APPROVE")] == [10]
    await svc.decide(db, people[10], req, False, "请核对")
    people[7].roles = "USER,APPROVER"
    people[1].manager_id = 10
    await svc.update(db, people[10], req, data)
    assert req.created_by == 1 and req.approver_id == 7
    assert not await svc.approver_capacity(db, people[10], req)
    assert [t.user_id for t in await _open(db, "APPROVE")] == [7]
    await svc.decide(db, people[1], req, True, None)
    assert req.decided_as == "SELF_REVIEW" and not await _open(db, "APPROVE")


@pytest.mark.asyncio
async def test_authorized_owner_can_review_proxy_request_without_extra_todos(records):
    db, people, req = records
    people[1].roles = "USER,APPROVER"
    req.created_by = 10
    people[6].manager_id = 4
    db.add(Delegate(principal_id=2, agent_id=6, start_at=clock.now() - timedelta(hours=1),
                    end_at=clock.now() + timedelta(hours=1)))
    await db.flush()
    await svc.reconcile_assignments(db)
    assert {t.user_id for t in await _open(db, "APPROVE")} == {2, 6}
    for uid in (1, 2, 6):
        row, = await routes.list_reqs(scope="approve", user=people[uid], db=db)
        assert row["can_approve"] and row["approver"] == people[2].name
    assert not await svc.approver_capacity(db, people[10], req)
    await svc.decide(db, people[1], req, False, "本人核对后驳回")
    assert req.status == "REJECTED" and req.decided_by == 1 and req.decided_as == "SELF_REVIEW"
    assert req.logs[-1]["snapshot"]["decided_as"] == "SELF_REVIEW"
    assert not await _open(db, "APPROVE")
    with pytest.raises(BizError, match="已处理"):
        await svc.decide(db, people[2], req, True, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["revoked", "disabled", "clearing"])
async def test_self_review_rechecks_permission_and_eligibility(records, change):
    db, people, req = records
    owner = people[1]
    owner.roles = "USER,APPROVER"
    await svc.reconcile_assignments(db)
    assert await svc.approver_capacity(db, owner, req) == "SELF_REVIEW"
    if change == "revoked":
        owner.roles = "USER,KEEPER,FINANCE"
    elif change == "disabled":
        owner.active = False
    else:
        owner.wecom_userid = "clearing-owner"
        await kv_set(db, PENDING_KEY, {"1": owner.wecom_userid})
    await db.flush()
    assert not await routes.list_reqs(scope="approve", user=owner, db=db)
    with pytest.raises(BizError) as err:
        await svc.decide(db, owner, req, True, None)
    assert err.value.status_code == 403
    assert req.status == "PENDING" and [t.user_id for t in await _open(db, "APPROVE")] == [2]


@pytest.mark.asyncio
async def test_clearing_manager_and_revoked_fallback(records):
    db, people, req = records
    people[2].wecom_userid = "old-manager"
    await kv_set(db, PENDING_KEY, {"2": "old-manager"})
    await svc.reconcile_assignments(db)
    assert req.approver_id == 7
    assert not await svc.approver_capacity(db, people[2], req)
    people[7].roles = "USER"
    await svc.reconcile_assignments(db)
    assert req.approver_id == 10 and not await svc.approver_capacity(db, people[7], req)
    assert [t.user_id for t in await _open(db, "APPROVE")] == [10]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["disabled", "revoked", "clearing"])
async def test_checked_handover_blocks_release_and_auto_binding(records, change):
    db, people, req = records
    await svc.decide(db, people[2], req, True, None)
    assert sorted(t.user_id for t in await _open(db, "ISSUE")) == [8, 9]
    await svc.claim_issue(db, people[8], req)
    if change == "disabled":
        people[8].active = False
    elif change == "revoked":
        people[8].roles = "USER"
    else:
        people[8].wecom_userid = "old-keeper"
        await kv_set(db, PENDING_KEY, {"8": "old-keeper"})
    db.add(ErpDoc(id=1, no="LL-1", source="API", doc_type="LL", doc_date=clock.today(), remark=req.no,
                  erp_doc_status="C", erp_cancel_status="A",
                  lines=[ErpLine(id=1, line_no=1, material_id=1, qty=3, project_code="P")]))
    await svc.reconcile_assignments(db)
    assert req.issue_claimed_by == 8
    assert [t.user_id for t in await _open(db, "ISSUE")] == [10]
    assert await erp.auto_bind(db) == 0
    detail = await req_out(db, req, viewer=people[10])
    assert detail["issue_claim_invalid"] and detail["can_claim_issue"]
    assert not any(detail[k] for k in ("can_bind_issue", "can_release_issue", "can_return_req"))
    with pytest.raises(BizError, match="核对"):
        await svc.release_issue(db, people[10], req)
    with pytest.raises(BizError, match="核对"):
        await svc.claim_issue(db, people[10], req)
    with pytest.raises(BizError, match="核对"):
        await svc.claim_issue(db, people[9], req, checked_claimant_id=8)
    with pytest.raises(BizError, match="变化"):
        await svc.claim_issue(db, people[10], req, checked_claimant_id=9)
    await svc.claim_issue(db, people[10], req, checked_claimant_id=8)
    assert req.logs[-1]["action"] == "ISSUE_HANDOVER"
    assert await erp.auto_bind(db) == 1
    assert req.logs[-1]["snapshot"]["claimant_id"] == 10
    await svc.release_issue(db, people[10], req)
    assert [t.user_id for t in await _open(db, "ISSUE")] == [9]


@pytest.mark.asyncio
async def test_permissions_and_stale_decision(records):
    db, people, req = records
    people[1].roles = ""
    assert not svc.can_manage(people[1], req)
    with pytest.raises(BizError, match="申请人"):
        await svc.create(db, people[1], {})
    people[1].clearance_only = True
    assert svc.can_manage(people[1], req)
    detail = await routes.get_req(req.id, people[1], db)
    assert detail["can_cancel"] and not detail["can_edit"] and not detail["can_delete"]
    req.created_by = 6
    people[6].clearance_only = True
    assert not svc.can_manage(people[6], req)
    await db.flush()
    # 模拟另一事务先写入结果，本会话仍持有旧对象。
    await db.execute(update(Requisition).where(Requisition.id == req.id).values(
        status="REJECTED", decided_by=7).execution_options(synchronize_session=False))
    assert req.status == "PENDING"
    with pytest.raises(BizError, match="已处理"):
        await svc.decide(db, people[2], req, True, None)
    assert req.status == "REJECTED" and req.decided_by == 7
    assert not await _open(db, "ISSUE")


@pytest.mark.asyncio
async def test_clearance_only_hides_proxy_and_old_approval_history(records):
    db, people, req = records
    req.created_by = 6
    req.status, req.decided_by = "APPROVED", 6
    await db.flush()
    former = people[6]
    former.clearance_only = True
    for scope in ("mine", "approve", "approved_by_me", "all"):
        assert not await routes.list_reqs(scope=scope, user=former, db=db)
    with pytest.raises(BizError):
        await routes.get_req(req.id, user=former, db=db)
    people[1].clearance_only = True
    own = await routes.list_reqs(scope="mine", user=people[1], db=db)
    assert [r["id"] for r in own] == [req.id]
    assert (await routes.get_req(req.id, user=people[1], db=db))["id"] == req.id

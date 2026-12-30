"""续期和改归还日的派审、列表和决议，仅使用独立 SQLite 内存库。"""
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.errors import BizError
from app.db.models import Delegate, LedgerLine, Todo, User
from app.db.schema import ensure_schema_async
from app.modules.ledger import routes
from app.modules.ledger.services import assignments, lineops
from app.modules.ops.routes import _syncable_wecom_todos
from app.platform.common import add_todo


@pytest_asyncio.fixture
async def records():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await ensure_schema_async(engine)
        async with AsyncSession(engine, autoflush=False, expire_on_commit=False) as db:
            people = {i: User(id=i, name=f"人员{i}", username=f"u{i}", roles="USER", password_hash="-")
                      for i in range(1, 7)}
            people[1].manager_id = 2
            people[2].manager_id = people[3].manager_id = 4
            people[5].roles = "USER,APPROVER"
            people[6].roles = "USER,ADMIN"
            delegate = Delegate(principal_id=2, agent_id=3, start_at=clock.now() - timedelta(days=1),
                                end_at=clock.now() + timedelta(days=1))
            line = LedgerLine(id=1, user_id=1, holder_id=1, code="L1", qty=10, signed=True, long_cycle=True,
                              material_id=1, project_id=1, requisition_id=1, due_date=clock.today() + timedelta(days=3))
            db.add_all([*people.values(), delegate, line])
            await db.flush()
            yield db, people, line, delegate
    finally:
        await engine.dispose()


async def _reviewers(db):
    return list(await db.scalars(select(Todo.user_id).where(
        Todo.kind == "LINE_APPROVE", Todo.state == "OPEN", Todo.is_notice.is_(False),
    ).order_by(Todo.user_id)))


@pytest.mark.asyncio
async def test_wecom_sync_excludes_unassigned_viewers_and_expired_delegates(records):
    db, people, line, delegate = records
    await lineops.renew_request(db, line, people[1], 1, "继续使用")
    tasks = list(await db.scalars(select(Todo).where(Todo.kind == "LINE_APPROVE").order_by(Todo.user_id)))
    assert [t.user_id for t in tasks] == [2, 3]
    for uid in (1, 2, 3):
        assert await _syncable_wecom_todos(db, people[uid], tasks) == tasks
    for uid in (4, 5):
        assert not await _syncable_wecom_todos(db, people[uid], tasks)
    delegate.end_at = clock.now()
    await db.flush()
    assert not await _syncable_wecom_todos(db, people[3], tasks)
    assert await _syncable_wecom_todos(db, people[1], tasks) == tasks[:1]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["APPROVER", "ADMIN"])
async def test_renew_allows_authorized_holder_and_assignees_only(records, role):
    db, people, line, _ = records
    people[1].roles = f"USER,{role}"
    await db.flush()
    event = await lineops.renew_request(db, line, people[1], 1, "继续使用")
    assert await _reviewers(db) == [2, 3]
    for uid in (4, 5, 6):
        assert not await routes.line_requests(people[uid], db)
        for approve in (True, False):
            with pytest.raises(BizError) as err:
                await lineops.line_request_decide(db, event, people[uid], approve, "意见")
            assert err.value.status_code == 403
    for uid in (1, 2, 3):
        row, = await routes.line_requests(people[uid], db)
        assert row["id"] == event.id and row["can_approve"]
    row, = await routes.line_requests(people[6], db, scope="manage")
    assert row["id"] == event.id and not row["can_approve"]
    with pytest.raises(BizError) as err:
        await routes.line_requests(people[5], db, scope="manage")
    assert err.value.status_code == 403
    people[6].active = False
    await db.flush()
    with pytest.raises(BizError) as err:
        await routes.line_requests(people[6], db, scope="manage")
    assert err.value.status_code == 403
    before = line.due_date
    await lineops.line_request_decide(db, event, people[1], True, None)
    assert event.reviewed_by == 1 and event.status == "EFFECTIVE" and line.due_date > before
    assert await _reviewers(db) == []
    with pytest.raises(BizError, match="已处理"):
        await lineops.line_request_decide(db, event, people[3], False, "重复决议")


@pytest.mark.asyncio
async def test_manager_submitting_due_change_cannot_review_it(records):
    db, people, line, _ = records
    people[2].roles = "USER,ADMIN"
    await db.flush()
    event = await lineops.due_change_request(db, line, people[2], clock.today() + timedelta(days=10), "代登记")
    assert await _reviewers(db) == [4]
    assert not await routes.line_requests(people[2], db)
    row, = await routes.line_requests(people[4], db)
    assert (row["holder_id"], row["holder"]) == (1, people[1].name)
    assert (row["operator_id"], row["operator"]) == (2, people[2].name)
    with pytest.raises(BizError, match="不能审核自己"):
        await lineops.line_request_decide(db, event, people[2], True, None)
    await lineops.line_request_decide(db, event, people[4], True, None)
    assert line.due_date == clock.today() + timedelta(days=10)


@pytest.mark.asyncio
async def test_expiry_and_single_fallback_remove_legacy_role_tasks(records):
    db, people, line, delegate = records
    event = await lineops.renew_request(db, line, people[1], 2, "实验延期")
    await add_todo(db, 5, "LINE_APPROVE", "旧审核岗待办", "event", event.id)
    delegate.end_at = clock.now()
    await db.flush()
    assert not await routes.line_requests(people[3], db)
    with pytest.raises(BizError) as err:
        await lineops.line_request_decide(db, event, people[3], True, None)
    assert err.value.status_code == 403
    await assignments.sync_line_requests(db)
    assert await _reviewers(db) == [2]
    people[1].manager_id = None
    await db.flush()
    await assignments.sync_line_requests(db)
    assert await _reviewers(db) == [5]
    people[5].active = False
    await db.flush()
    await assignments.sync_line_requests(db)
    assert await _reviewers(db) == [6]
    row, = await routes.line_requests(people[6], db, scope="manage")
    assert row["can_approve"]
    await lineops.line_request_decide(db, event, people[6], False, "试验已结束")
    assert event.status == "REJECTED" and await _reviewers(db) == []


@pytest.mark.asyncio
async def test_delegate_becomes_primary_without_resetting_deadline(records):
    db, people, line, _ = records
    event = await lineops.renew_request(db, line, people[1], 1, "继续使用")
    task = await db.scalar(select(Todo).where(Todo.kind == "LINE_APPROVE", Todo.user_id == 3))
    assert task.title.endswith("【代理】")
    original = task.id, task.due_at
    people[1].manager_id = 3
    await db.flush()
    await assignments.sync_line_requests(db)
    assert await _reviewers(db) == [3]
    await db.refresh(task)
    assert (task.id, task.due_at) == original and not task.title.endswith("【代理】")
    assert not await routes.line_requests(people[2], db)
    await lineops.line_request_decide(db, event, people[3], True, None)
    assert event.reviewed_by == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("can_review", [False, True])
async def test_submission_without_independent_reviewer_requires_review_permission(records, can_review):
    db, people, line, _ = records
    people[1].manager_id = None
    people[1].roles = "USER,ADMIN" if can_review else "USER"
    people[5].active = people[6].active = False
    await db.flush()
    if not can_review:
        with pytest.raises(BizError, match="找不到审核人"):
            await lineops.renew_request(db, line, people[1], 1, "继续使用")
        assert not await _reviewers(db)
        return
    event = await lineops.renew_request(db, line, people[1], 1, "继续使用")
    assert event.status == "PENDING" and await _reviewers(db) == [1]
    await lineops.line_request_decide(db, event, people[1], False, "无需延期")
    assert event.status == "REJECTED" and event.reviewed_by == 1
    assert await _reviewers(db) == []


@pytest.mark.asyncio
async def test_self_review_moves_to_current_holder_and_follows_role_changes(records):
    db, people, line, _ = records
    people[1].roles = "USER,APPROVER"
    await db.flush()
    new_due = clock.today() + timedelta(days=15)
    event = await lineops.due_change_request(db, line, people[1], new_due, "项目延期")
    assert await routes.line_requests(people[1], db)
    # 转交后原申请人不能继续自审，改由新的持有人按其当前权限办理。
    line.holder_id = 5
    people[5].manager_id = 2
    await db.flush()
    assert not await routes.line_requests(people[1], db)
    with pytest.raises(BizError) as err:
        await lineops.line_request_decide(db, event, people[1], True, None)
    assert err.value.status_code == 403
    assert await routes.line_requests(people[5], db)
    people[5].roles = "USER,KEEPER,FINANCE"
    await db.flush()
    assert not await routes.line_requests(people[5], db)
    with pytest.raises(BizError) as err:
        await lineops.line_request_decide(db, event, people[5], True, None)
    assert err.value.status_code == 403
    people[5].roles = "USER,APPROVER"
    await db.flush()
    await lineops.line_request_decide(db, event, people[5], True, None)
    assert event.reviewed_by == 5 and line.due_date == new_due
    assert not await _reviewers(db)

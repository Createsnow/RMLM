"""领料催办随审核资格失效。仅使用内存库和模拟企微客户端。"""
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.config import settings
from app.db.models import Delegate, ReqItem, Requisition, Todo, User
from app.db.schema import ensure_schema_async
from app.modules import ALL_MODULES
from app.modules.ops.services.jobs import _approvals
from app.modules.requisition.services import requisition
from app.platform.common import add_todo, close_todo
from app.platform.registry import run_module_startup_hooks
from app.platform.wecom import push


@pytest_asyncio.fixture
async def reminded(monkeypatch):
    run_module_startup_hooks(ALL_MODULES)
    monkeypatch.setattr(settings, "wecom_corp_id", "test")
    monkeypatch.setattr(settings, "wecom_agent_id", 1)
    monkeypatch.setattr(settings, "wecom_secret", "test")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await ensure_schema_async(engine)
        async with AsyncSession(engine, autoflush=False, expire_on_commit=False) as db:
            now = clock.now()
            # 使用人 1 的主审为 2，代理人 3 与 2 同级。
            users = {i: User(id=i, username=f"u{i}", name=f"人员{i}", wecom_userid=f"wx{i}",
                             manager_id=manager, password_hash="-")
                     for i, manager in enumerate((2, 4, 4, None), 1)}
            delegate = Delegate(principal_id=2, agent_id=3, start_at=now - timedelta(hours=6),
                                end_at=now + timedelta(hours=1))
            req = Requisition(id=1, no="REQ-20261230-0001", user_id=1, created_by=1, approver_id=2,
                              project_id=1, reason_code="R01", remark="催办", expected_return=now.date(),
                              created_at=now - timedelta(hours=5), items=[ReqItem(material_id=1, qty=1)])
            db.add_all([*users.values(), delegate, req])
            await requisition.reconcile_assignments(db)
            assert await _approvals(db) == {"remind": 1, "escalate": 0}
            notices = {t.user_id: t for t in await db.scalars(select(Todo).where(Todo.is_notice))}
            assert notices.keys() == {2, 3} and all(t.push_state == "PENDING" for t in notices.values())
            yield db, users, req, delegate, notices
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_expired_delegate_retires_only_their_reminder(reminded, legacy):
    db, _, req, delegate, notices = reminded
    tasks = {t.user_id: t.id for t in await db.scalars(select(Todo).where(Todo.kind == "APPROVE"))}
    assert {uid: t.parent_id for uid, t in notices.items()} == tasks
    if legacy:
        for t in notices.values():
            t.parent_id = None
            t.title = f"领料申请 {req.no} 已超过 4 小时未审核，请尽快处理"
    other = await add_todo(db, 3, "NOTICE", f"同事修改了领料申请 {req.no}", "req", req.id, notice=True)
    delegate.end_at = clock.now()
    await requisition.reconcile_assignments(db)
    assert (await _approvals(db))["remind"] == 0
    rows = dict((await db.execute(select(Todo.id, Todo.push_state).where(Todo.state == "OPEN"))).all())
    assert set(rows) == {tasks[2], notices[2].id, other.id}
    assert rows[notices[2].id] == rows[other.id] == "PENDING"
    await db.refresh(notices[2])
    assert notices[2].parent_id == tasks[2]
    await db.refresh(notices[3])
    assert notices[3].state == "DONE" and notices[3].push_state is None


@pytest.mark.asyncio
async def test_completed_round_retires_pending_history_without_rewriting_sent_receipts(reminded):
    db, _, req, _, notices = reminded
    req.status = "REJECTED"
    notices[2].push_state = "SENT"
    notices[3].push_state = "WAIT"
    read_at = clock.now() - timedelta(minutes=1)
    await close_todo(db, notices[3], done_at=read_at)
    await requisition.reconcile_assignments(db)
    for t in notices.values():
        await db.refresh(t)
        assert t.state == "DONE"
    assert notices[2].push_state == "SENT"
    assert notices[3].push_state is None and notices[3].done_at == read_at


@pytest.mark.asyncio
async def test_previous_round_legacy_reminder_for_same_person_is_retired(reminded):
    db, _, req, _, notices = reminded
    title = f"领料申请 {req.no} 已超过 4 小时未审核，请尽快处理"
    old = await add_todo(db, 2, "NOTICE", title, "req", req.id, notice=True,
                         created_at=req.created_at - timedelta(days=1))
    await requisition.reconcile_assignments(db)
    await db.refresh(old)
    assert old.state == "DONE" and old.push_state is None
    assert notices[2].state == "OPEN" and notices[2].push_state == "PENDING"


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["approve", "reject", "cancel"])
async def test_finishing_review_retires_reminders_but_keeps_result(reminded, action):
    db, users, req, _, notices = reminded
    if action == "cancel":
        await requisition.cancel(db, users[1], req)
    else:
        await requisition.decide(db, users[2], req, action == "approve", "已核对")
        result = await db.scalar(select(Todo).where(Todo.user_id == 1, Todo.is_notice))
        assert result.state == "OPEN" and result.push_state == "PENDING"
    for t in notices.values():
        await db.refresh(t)
        assert t.state == "DONE" and t.push_state is None


@pytest.mark.asyncio
@pytest.mark.parametrize("already_read", [False, True])
async def test_delivery_rechecks_delegation_before_next_assignment_sweep(reminded, already_read):
    db, _, _, delegate, notices = reminded
    if already_read:
        await close_todo(db, notices[3], done_at=clock.now() - timedelta(minutes=1))
    read_time = notices[3].done_at
    delegate.end_at = clock.now()
    await db.flush()
    client = AsyncMock()
    await push.push_pending(db, ids=[t.id for t in notices.values()], client=client)
    client.send_card.assert_awaited_once()
    assert client.send_card.await_args.args[0] == ["wx2"]
    await db.refresh(notices[3])
    assert notices[3].state == "DONE" and notices[3].push_state is None
    if already_read:
        assert notices[3].done_at == read_time

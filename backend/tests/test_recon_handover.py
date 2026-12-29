"""只用内存库验证对账交接、实物收货及同名损耗统计。"""
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.errors import BizError
from app.db import Base
from app.db.models import DocRecon, ErpDoc, ErpLine, Event, LedgerLine, Material, Project, Requisition, Todo, User
from app.modules.erp.services import erp
from app.modules.recon.services import recon
from app.modules.reports.services import reports
from app.platform.common import PENDING_KEY, kv_get, kv_set


@pytest.fixture(scope="session")
def _schema():
    """跳过全局数据库初始化。"""


@pytest.fixture
def _clean():
    """每个用例自行创建和销毁内存库。"""


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            for uid, role in enumerate(("KEEPER", "KEEPER", "FINANCE", "USER", "USER", "ADMIN"), 1):
                session.add(User(id=uid, username=f"u{uid}", name="同名" if uid in (4, 5) else f"经办{uid}",
                                 emp_no=f"T{uid}", wecom_userid=f"wx{uid}", password_hash="-", roles=role))
            day = date(2026, 11, 2)
            session.add_all([Material(id=1, code="M", name="线", unit="米"), Project(id=1, code="P", name="项目")])
            for i, original in enumerate((4, 5), 1):
                session.add_all([
                    Requisition(id=i, no=f"REQ{i}", user_id=original, created_by=original, reason_code="R01",
                                project_id=1, remark="", expected_return=day),
                    ErpDoc(id=i, no=f"LL-{i}", source="API", doc_type="LL", doc_date=day),
                    ErpLine(id=i, doc_id=i, line_no=1, material_id=1, qty=i * 10),
                    LedgerLine(id=i, erp_line_id=i, requisition_id=i, code=f"L{i}", project_id=1, user_id=original,
                               holder_id=5, issued_by=1, material_id=1, qty=i * 10, due_date=day, signed=True),
                    DocRecon(id=i, erp_doc_id=i, erp_doc_no=f"LL-{i}", doc_type="LL", period="2026-11",
                             state="PENDING" if i == 1 else "CLOSED", owner_id=1, issue_count=1),
                ])
            await session.flush()
            yield session
    finally:
        await engine.dispose()


async def _open(db, kind):
    return list(await db.scalars(select(Todo).where(Todo.kind == kind, Todo.state == "OPEN")))


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["role", "disable", "clearing"])
async def test_recon_public_only_when_no_active_handler(db, change):
    old, new = await db.get(User, 1), await db.get(User, 2)
    first, closed = await db.get(DocRecon, 1), await db.get(DocRecon, 2)
    assert not await recon.list_doc_recons(db, new, scope="unclaimed", skip_sync=True)
    due = clock.now() + timedelta(hours=5)
    task = Todo(ref_type="docrecon", ref_id=1, kind="RECON_CONFIRM", title="原待办",
                user_id=old.id, due_at=due, push_state="WAIT")
    db.add(task)
    if change == "role":
        old.roles = "USER"
    elif change == "disable":
        old.active = False
    else:
        await kv_set(db, PENDING_KEY, {"1": old.wecom_userid})
    await db.flush()
    await recon.sync_assignments(db)
    await recon.sync_assignments(db)
    current, = await _open(db, "RECON_CONFIRM")
    assert current.user_id == new.id and current.due_at == due
    # 批量销项会让 SQL CASE 字段过期，异步会话显式刷新后再读销项结果。
    await db.refresh(task)
    assert task.state == "DONE" and task.push_state is None
    view = await recon.build_view_filter(db, [first, closed])
    assert view(new, first.id) and not view(old, first.id) and not view(new, closed.id)
    listing = await recon.list_doc_recons(db, new, scope="unclaimed", page=1, include_summary=True, skip_sync=True)
    assert listing["summary"]["unclaimed_docs"] == 1 and listing["total"] == 1
    row, = listing["items"]
    assert row["needs_handover"] and row["can_claim"] and row["historical_handlers"] == [old.name]
    await recon.claim_doc(db, new, first)
    assert not await recon.list_doc_recons(db, new, scope="unclaimed", skip_sync=True)
    assert (await kv_get(db, "recon_handover:1"))[0]["previous"] == 1
    assert first.owner_id == 2 and closed.owner_id == 1 and (await db.get(LedgerLine, 1)).issued_by == 1
    with pytest.raises(BizError):
        await recon.claim_doc(db, new, closed)


@pytest.mark.asyncio
async def test_manual_handover_preserves_history_without_granting_access(db):
    old, new = await db.get(User, 1), await db.get(User, 2)
    first = await db.get(DocRecon, 1)
    (await db.get(LedgerLine, 1)).issued_by = None
    first.claimed_at = clock.now()
    old.roles = "USER"
    await db.flush()
    await recon.claim_doc(db, new, first)
    old.roles = "KEEPER"
    await db.flush()
    await recon.sync_assignments(db)
    row, = await recon.list_doc_recons(db, new, owner_id=old.id, skip_sync=True)
    assert row["historical_handlers"] == [old.name] and row["handler_ids"] == [new.id]
    assert not (await recon.build_view_filter(db, [first]))(old, first.id)
    task, = await _open(db, "RECON_CONFIRM")
    assert task.user_id == new.id
    await recon.on_line_bound(db, 1, 1, new)
    assert (await kv_get(db, "recon_archive:1:1"))["handovers"][0]["previous"] == old.id
    assert not await kv_get(db, "recon_handover:1")


@pytest.mark.asyncio
async def test_remaining_handler_and_first_confirmation_survive_handover(db):
    old, new = await db.get(User, 1), await db.get(User, 2)
    admin, fin = await db.get(User, 6), await db.get(User, 3)
    first = await db.get(DocRecon, 1)
    (await db.get(Requisition, 1)).issue_claimed_by = 2
    old.roles = "USER"
    await db.flush()
    await recon.sync_assignments(db)
    row, = await recon.list_doc_recons(db, new, skip_sync=True)
    assert not row["is_unclaimed"] and row["handler_ids"] == [2]
    await recon.confirm_doc(db, new, first, "首次")
    confirmed = first.confirmed_at
    with pytest.raises(BizError) as error:
        await recon.confirm_doc(db, admin, first, "第二次")
    assert error.value.status_code == 409
    assert (first.confirmed_by, first.confirmed_at, first.confirm_note) == (2, confirmed, "首次")
    task, = await _open(db, "RECON_CLOSE")
    assert task.user_id == fin.id
    fin.roles = "USER"
    await db.flush()
    await recon.sync_assignments(db)
    task, = await _open(db, "RECON_CLOSE")
    assert task.user_id == admin.id
    await recon.reopen_doc(db, admin, first)
    assert first.state == "PENDING" and not await _open(db, "RECON_CLOSE")
    await recon.confirm_doc(db, new, first, "重对")
    assert first.confirm_note == "重对"


@pytest.mark.asyncio
async def test_single_and_batch_receipt_keep_first_operator(db):
    old, new = await db.get(User, 1), await db.get(User, 2)
    doc, other = [ErpDoc(id=i, no=f"TL-{i}", doc_type="TL", doc_date=clock.today(),
                         erp_doc_status="C", erp_cancel_status="A") for i in (3, 4)]
    db.add_all([doc, other])
    await db.flush()
    await erp.warehouse_receive(db, old, doc)
    initial = doc.received_at
    repeated = set()
    await erp.warehouse_receive(db, new, doc, repeated=repeated)
    assert repeated == {3} and doc.received_by == 1 and doc.received_at == initial
    repeated.clear()
    rows = await erp.warehouse_receive_batch(db, new, [4, 3, 3], repeated=repeated)
    assert repeated == {3} and [r.received_by for r in rows] == [2, 1]
    assert doc.received_at == initial


@pytest.mark.asyncio
async def test_loss_by_original_id_even_after_transfer_and_rename(db):
    admin = await db.get(User, 6)
    db.add_all([Event(line_id=i, etype="CONSUME", qty=q, is_loss=True, holder_id=5, operator_id=5)
                for i, q in ((1, 1), (2, 4))])
    await db.flush()
    result = await reports.loss_report(db, admin)
    assert {row["user_id"]: row["rate"] for row in result["by_user"]} == {4: 10, 5: 20}
    assert {row["emp_no"] for row in result["by_user"]} == {"T4", "T5"}
    assert result["by_material"][0]["rate"] == 16.7
    (await db.get(User, 4)).name = "新姓名"
    await db.flush()
    people = (await reports.loss_report(db, admin))["by_user"]
    assert {row["user_id"]: row["name"] for row in people} == {4: "新姓名", 5: "同名"}
    assert all("emp_no" not in row for row in people)

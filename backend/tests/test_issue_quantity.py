"""出库配单的数量边界。仅使用独立内存库，直接覆盖手工、批量和自动配单服务。"""
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import settings
from app.core.errors import BizError
from app.db.models import ErpDoc, ErpLine, LedgerLine, Material, Project, ReqItem, Requisition, Todo, User
from app.db.schema import ensure_schema_async
from app.modules.erp.services import erp


DAY = date(2026, 11, 2)
REQ = "REQ-20261102-0001"
OTHER = "REQ-20261102-0002"


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await ensure_schema_async(engine)
        async with AsyncSession(engine, autoflush=False, expire_on_commit=False) as session:
            session.add_all([
                User(id=1, username="keeper", name="经办人", roles="KEEPER", password_hash="-"),
                User(id=2, username="user", name="使用人", roles="USER", password_hash="-"),
                Project(id=1, code="P1", name="测试项目"),
                Material(id=1, code="M1", name="同名物料", unit="米"),
                Material(id=2, code="M2", name="同名物料", unit="米"),
                Requisition(id=1, no=REQ, status="APPROVED", issue_claimed_by=1, user_id=2, created_by=2,
                            project_id=1, reason_code="R01", remark="", expected_return=DAY,
                            items=[ReqItem(id=1, material_id=1, qty=10), ReqItem(id=2, material_id=2, qty=5)]),
            ])
            await session.flush()
            yield session
    finally:
        await engine.dispose()


def _doc(i, qty, *, material=1, source="API", remark=REQ):
    return ErpDoc(id=i, no=f"LL-{i}", source=source, doc_type="LL", doc_date=DAY, remark=remark,
                  erp_doc_status="C", erp_cancel_status="A",
                  lines=[ErpLine(id=i, line_no=1, material_id=material, qty=qty, project_code="P2")])


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second", [(10, 10), (6, 5), (5, 6)])
async def test_auto_bind_leaves_conflicting_candidates_for_manual_choice(db, first, second):
    db.add_all([_doc(1, first), _doc(2, second, source="IMPORT"), _doc(3, 5, material=2)])
    await db.flush()
    assert await erp.auto_bind(db) == 1  # 不影响另一物料
    assert await erp.auto_bind(db) == 0
    assert (await db.scalars(select(LedgerLine.erp_line_id))).all() == [3]
    assert (await db.scalars(select(Todo.kind))).all() == ["SIGN"]
    assert {row["erp_line_id"] for row in await erp.suggestions(db)} == {1, 2}
    chosen = await erp.bind(db, await db.get(User, 1), 1, 2, expected_qty=Decimal(second))
    assert chosen.erp_line_id == 2
    assert await erp.auto_bind(db) == 0


@pytest.mark.asyncio
async def test_auto_bind_sums_only_eligible_batches_once_and_respects_prior_issue(db):
    db.add(_doc(1, 4))
    await db.flush()
    assert await erp.auto_bind(db) == 1
    db.add_all([_doc(2, "3.001", remark=f"{REQ} {REQ}"), _doc(3, 3), _doc(4, 6, source="MANUAL")])
    await db.flush()
    assert await erp.auto_bind(db) == 0  # 4 + 3.001 + 3 超量
    (await db.get(ErpLine, 3)).qty = Decimal("2.999")
    await db.flush()
    assert await erp.auto_bind(db) == 2
    assert set((await db.scalars(select(LedgerLine.erp_line_id))).all()) == {1, 2, 3}
    assert await erp.suggestions(db) == []


@pytest.mark.asyncio
async def test_auto_bind_keeps_unclaimed_candidates_and_manual_choice_ignores_project_and_remark(db):
    db.add_all([
        Requisition(id=2, no=OTHER, status="APPROVED", user_id=2, created_by=2, project_id=1,
                    reason_code="R01", remark="", expected_return=DAY, items=[ReqItem(material_id=1, qty=10)]),
        _doc(1, 10, remark=f"{REQ} {OTHER}"), _doc(2, 10, remark=OTHER),
    ])
    await db.flush()
    assert await erp.auto_bind(db) == 0
    suggestions = await erp.suggestions(db)
    assert {r["req_no"] for r in suggestions if r["erp_line_id"] == 1} == {REQ, OTHER}
    assert all(r["req_project"] == "P1" and r["erp_project_code"] == "P2" for r in suggestions)
    line = await erp.bind(db, await db.get(User, 1), 1, 2, expected_qty=Decimal("10"))
    assert line.qty == 10 and line.project_id == 1


@pytest.mark.asyncio
async def test_legacy_over_issue_setting_cannot_relax_manual_batch_or_auto_limit(db, monkeypatch):
    monkeypatch.setattr(settings, "over_issue_pct", 10, raising=False)
    db.add_all([_doc(1, 11), _doc(2, 6, source="MANUAL"), _doc(3, 5, source="MANUAL")])
    await db.flush()
    keeper = await db.get(User, 1)
    assert await erp.auto_bind(db) == 0
    assert {r["erp_line_id"] for r in await erp.suggestions(db)} == {2, 3}
    with pytest.raises(BizError, match="超过"):
        await erp.bind(db, keeper, 1, 1, expected_qty=Decimal("11"))
    with pytest.raises(BizError, match="超过"):
        await erp.bind_batch(db, keeper, [(1, 2, Decimal("6")), (1, 3, Decimal("5"))])
    assert await db.scalar(select(LedgerLine.id)) is None
    assert await db.scalar(select(Todo.id)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("changes,error", [
    ({"material_id": 2}, "物料编码"),
    ({"qty": 0}, "数量为 0"),
    ({"qty": -1}, "负数"),
    ({"qty": 4}, "重新选单"),
])
async def test_batch_rechecks_current_erp_line_and_rolls_back_previous_rows(db, changes, error):
    docs = [_doc(1, 5), _doc(2, 5)]
    db.add_all(docs)
    await db.flush()
    # 同步改量或换料后保留旧 ORM 对象，验证提交时从数据库重新取值。
    await db.execute(update(ErpLine).where(ErpLine.id == 2).values(**changes).execution_options(synchronize_session=False))
    assert docs[1].lines[0].qty == 5 and docs[1].lines[0].material_id == 1
    with pytest.raises(BizError, match=error):
        await erp.bind_batch(db, await db.get(User, 1), [(1, 1, Decimal("5")), (1, 2, Decimal("5"))])
    assert await db.scalar(select(LedgerLine.id)) is None
    assert await db.scalar(select(Todo.id)) is None

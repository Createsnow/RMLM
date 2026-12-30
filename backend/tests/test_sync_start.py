"""金蝶领料单首次同步起始日期：首次 / 全量只拉起始日期之后的单据，之后按水位增量（.env K3_SYNC_START_DATE / MONTHS）。"""
import asyncio
from datetime import date, datetime, timedelta

import pytest

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.core.errors import BizError
from app.modules.erp.services import doc_sync

from .helpers import fake_doc_reader


def _sync(reader, full=False):
    async def _run():
        async with dbmod.SessionLocal() as db:
            out = await doc_sync.sync_docs(db, full=full, reader=reader)
            await db.commit()
            return out

    return asyncio.run(_run())


def test_months_ago_clamps_month_end():
    assert doc_sync._months_ago(date(2026, 11, 26), 3) == date(2026, 8, 26)
    assert doc_sync._months_ago(date(2026, 5, 31), 3) == date(2026, 2, 28)
    assert doc_sync._months_ago(date(2024, 5, 31), 3) == date(2024, 2, 29)
    assert doc_sync._months_ago(date(2026, 2, 15), 3) == date(2025, 11, 15)


def test_first_sync_uses_configured_months_for_default_range(org, monkeypatch):
    """默认同步起始时间为最近 3 个月（如 2026-12-16 → 2026-09-16 起），同时状态接口返回默认时间筛选框区间。"""
    clock.set_now(datetime(2026, 12, 16, 9, 0))
    monkeypatch.setattr(settings, "k3_sync_start_date", "")
    monkeypatch.setattr(settings, "k3_sync_start_months", 3)
    r = fake_doc_reader()
    st = _sync(r)
    r.fetch_docs.assert_awaited_once_with(datetime(2026, 9, 16), all_types=False)
    r.fetch_in_docs_with_sources.assert_awaited_once_with(datetime(2026, 9, 16), known_ll_nos=set(), all_types=False)
    r.__aexit__.assert_not_awaited()
    assert st["mode"] == "full" and st["since"] == "2026-09-16 00:00:00"
    status = org.ok(org.get("keeper", "/api/erp/docs/sync/status"))
    assert status["default_date_from"] == "2026-09-16"
    assert status["default_date_to"] == "2026-12-16"


def test_first_sync_defaults_to_three_months_then_incremental(org, monkeypatch):
    monkeypatch.setattr(settings, "k3_sync_start_date", "")
    monkeypatch.setattr(settings, "k3_sync_start_months", 3)
    want = datetime.combine(doc_sync._months_ago(clock.today(), 3), datetime.min.time())
    r = fake_doc_reader()
    st = _sync(r)
    r.fetch_docs.assert_awaited_once_with(want, all_types=False)
    assert st["mode"] == "full" and st["since"] == want.isoformat(sep=" ")
    # 第二次：已有水位，按水位增量，不再用起始日期
    _sync(r)
    assert r.fetch_docs.await_args_list[1].args[0] > want


def test_fixed_start_date_wins_and_full_sync_uses_it(org, monkeypatch):
    monkeypatch.setattr(settings, "k3_sync_start_date", "2026-06-01")
    r = fake_doc_reader()
    _sync(r)
    _sync(r, full=True)
    assert [call.args[0] for call in r.fetch_docs.await_args_list] == [datetime(2026, 6, 1)] * 2


def test_scoped_sync_calls_only_requested_k3_forms(org):
    async def _run():
        reader = fake_doc_reader()
        async with dbmod.SessionLocal() as db:
            await doc_sync.sync_docs(db, reader=reader, doc_scope="OUT", all_types=True)
            reader.fetch_docs.assert_awaited_once()
            assert reader.fetch_docs.await_args.kwargs["all_types"] is True
            reader.fetch_in_docs_with_sources.assert_not_awaited()

            await doc_sync.sync_docs(
                db, reader=reader, doc_scope="IN", date_field="FDate",
                date_from=date(2026, 10, 1), date_to=date(2026, 10, 31),
            )
            reader.fetch_docs.assert_awaited_once()
            reader.fetch_in_docs_with_sources.assert_awaited_once_with(
                datetime(2026, 10, 1), until=datetime(2026, 10, 31, 23, 59, 59),
                date_field="FDate", known_ll_nos=set(), all_types=False,
            )

            await doc_sync.sync_docs(db, reader=reader, doc_scope="IN", bill_nos=["TL1", "TL1", "TL2"])
            reader.fetch_docs_by_bill_nos.assert_awaited_once_with(["TL1", "TL2"], doc_scope="IN")
            reader.fetch_doc.assert_not_awaited()
            reader.__aexit__.assert_not_awaited()

    asyncio.run(_run())


def test_bad_start_date_reports_clear_error(org, monkeypatch):
    monkeypatch.setattr(settings, "k3_sync_start_date", "2026/06/01")
    with pytest.raises(BizError, match="K3_SYNC_START_DATE"):
        _sync(fake_doc_reader())


# ------------------------------------------------------------------ 网页设置自动同步开关与间隔
@pytest.fixture
def k3_on(monkeypatch):
    for k in ("k3_server_url", "k3_acct_id", "k3_username", "k3_app_id", "k3_app_secret"):
        monkeypatch.setattr(settings, k, "x")


def _tick(reader, monkeypatch):
    monkeypatch.setattr(doc_sync, "make_reader", lambda: reader)

    async def _run():
        async with dbmod.SessionLocal() as db:
            out = await doc_sync.quarter_sync(db)
            await db.commit()
            return out

    return asyncio.run(_run())


def test_default_auto_every_15_minutes(org, k3_on, monkeypatch):
    r = fake_doc_reader()
    _tick(r, monkeypatch)  # 从没同步过：立即同步
    clock.advance(timedelta(minutes=14, seconds=30))  # 巡检抖动：差几十秒也算到点
    _tick(r, monkeypatch)
    assert r.fetch_docs.await_count == 2
    clock.advance(timedelta(minutes=5))
    assert "skipped" in _tick(r, monkeypatch) and r.fetch_docs.await_count == 2


def test_web_interval_and_switch(org, k3_on, monkeypatch):
    assert org.c.put("/api/erp/docs/sync/settings", headers=org._h("keeper"),
                     json={"enabled": True, "interval": 60}).status_code == 403
    bad = org.c.put("/api/erp/docs/sync/settings", headers=org._h("admin"), json={"enabled": True, "interval": 20})
    assert bad.status_code == 400
    st = org.ok(org.c.put("/api/erp/docs/sync/settings", headers=org._h("admin"), json={"enabled": True, "interval": 60}))
    assert st["auto"]["enabled"] is True and st["auto"]["interval"] == 60

    r = fake_doc_reader()
    _tick(r, monkeypatch)
    for _ in range(3):  # 15 / 30 / 45 分钟：不满 1 小时不拉
        clock.advance(timedelta(minutes=15))
        _tick(r, monkeypatch)
    assert r.fetch_docs.await_count == 1
    clock.advance(timedelta(minutes=15))
    _tick(r, monkeypatch)
    assert r.fetch_docs.await_count == 2
    st = org.ok(org.get("keeper", "/api/erp/docs/sync/status"))
    assert st["auto"]["next_run_at"] == (clock.now() + timedelta(hours=1)).isoformat(sep=" ", timespec="minutes")

    # 关闭后定时不再拉，手动同步照常
    org.ok(org.c.put("/api/erp/docs/sync/settings", headers=org._h("admin"), json={"enabled": False, "interval": 60}))
    clock.advance(timedelta(days=1))
    _tick(r, monkeypatch)
    assert r.fetch_docs.await_count == 2
    assert org.ok(org.get("keeper", "/api/erp/docs/sync/status"))["auto"]["next_run_at"] is None


def test_sync_status_exposes_live_filter_fields_and_values(org, monkeypatch):
    """ERP 单据状态接口实时返回金蝶批量拉单、按单号取单及本页列表查询的全部筛选字段与当前值。"""
    monkeypatch.setattr(settings, "k3_use_org", "100")
    monkeypatch.setattr(settings, "k3_ll_bill_types", ["研发测试其他出库单", "客供领料其他出库单"])
    monkeypatch.setattr(settings, "k3_sync_start_date", "2026-08-01")

    # 首次同步前：FModifyDate 取起始日期
    st0 = org.ok(org.get("fin", "/api/erp/docs/sync/status"))
    flt0 = st0["filters"]
    batch0 = {x["field"]: x for x in flt0["k3_batch"]["fields"]}
    assert batch0["FormId"]["value"] == "STK_MisDelivery"
    assert batch0["FDocumentStatus"]["value"] == "ALL"
    assert batch0["FStockOrgId.FNumber"]["value"] == "100"
    assert batch0["FBillTypeID.FName / FBillTypeID.FNumber"]["value"] == ["研发测试其他出库单", "客供领料其他出库单"]
    assert batch0["FModifyDate"]["mode"] == "initial"
    assert batch0["FModifyDate"]["value"] == "2026-08-01 00:00:00"
    expr0 = flt0["k3_batch"]["filter_string"]
    assert "FDocumentStatus" not in expr0
    assert "FStockOrgId.FNumber='100'" in expr0
    assert "'研发测试其他出库单','客供领料其他出库单'" in expr0
    assert "FModifyDate>='2026-08-01 00:00:00'" in expr0

    batch_in0 = {x["field"]: x for x in flt0["k3_batch_in"]["fields"]}
    assert batch_in0["FormId"]["value"] == "STK_MISCELLANEOUS"
    assert batch_in0["FStockOrgId.FNumber"]["value"] == "100"
    assert batch_in0["FBillTypeID.FName / FBillTypeID.FNumber"]["value"] == []
    assert batch_in0["FSrcBillTypeId"]["value"] is None
    assert batch_in0["FModifyDate"]["mode"] == "initial"
    assert batch_in0["FModifyDate"]["value"] == "2026-08-01 00:00:00"
    assert flt0["k3_batch_in"]["only_linked_ll"] is False
    assert "FBillTypeID" not in flt0["k3_batch_in"]["filter_string"]
    assert "FSrcBillTypeId" not in flt0["k3_batch_in"]["filter_string"]
    assert "FModifyDate>='2026-08-01 00:00:00'" in flt0["k3_batch_in"]["filter_string"]

    fetch_one_fields = {x["field"] for x in flt0["k3_fetch_one"]["fields"]}
    assert fetch_one_fields == {"FormId", "FStockOrgId.FNumber", "FBillNo"}
    assert flt0["k3_fetch_one"]["doc_types"] == ["LL", "AB", "TL"]
    page_fields = {x["field"]: x for x in flt0["page_query"]["fields"]}
    assert page_fields["doc_type"]["options"] == ["LL", "AB", "TL"]
    assert "erp_bill_type" in page_fields
    assert page_fields["erp_doc_status"]["options"] == ["Z", "A", "B", "C", "D"]
    assert "posted" not in page_fields
    assert page_fields["q"]["targets"] == ["no", "erp_bill_type", "remark", "src_bill_no"]

    # 同步一次产生水位后：FModifyDate 自动切换为增量水位回退 10 分钟
    _sync(fake_doc_reader())
    st1 = org.ok(org.get("keeper", "/api/erp/docs/sync/status"))
    mod1 = next(x for x in st1["filters"]["k3_batch"]["fields"] if x["field"] == "FModifyDate")
    assert mod1["mode"] == "incremental"
    assert mod1["value"] == (clock.now() - doc_sync.OVERLAP).isoformat(sep=" ", timespec="seconds")
    assert f"FModifyDate>='{mod1['value']}'" in st1["filters"]["k3_batch"]["filter_string"]

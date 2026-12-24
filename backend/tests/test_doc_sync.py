"""金蝶单据自动拉取：审核并接单后系统自动生成领用行，金蝶审核生效后使用人签收。

金蝶不真正连接：用假读取器返回 ErpReader.fetch_docs 格式的单据。
"""
import asyncio
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.db.models import ErpDoc, ErpLine, LedgerLine, Todo, User
from app.modules.erp.services import doc_sync

from .helpers import erp_doc, make_req


class FakeDocReader:
    def __init__(self, rows=None, error=None):
        self.rows, self.error, self.calls = rows or [], error, []

    def fetch_docs(self, since=None):
        self.calls.append(since)
        if self.error:
            raise self.error
        return self.rows


def _ll(no, remark, lines, erp_doc_status="C", erp_cancel_status="A",
        modified=datetime(2026, 11, 2, 9, 30), doc_date=None):
    return {"no": no, "doc_type": "LL", "doc_date": doc_date or clock.today(),
            "erp_doc_status": erp_doc_status, "erp_cancel_status": erp_cancel_status,
            "erp_bill_type": "研发测试其他出库单", "erp_modified_at": modified,
            "remark": remark, "ref_doc_no": None, "modified_at": modified,
            "lines": [{"line_no": i + 1, "project_code": "PDJ001", "ref_line_no": None, **ln}
                      for i, ln in enumerate(lines)]}


@pytest.fixture
def reader(monkeypatch):
    r = FakeDocReader()
    monkeypatch.setattr(doc_sync, "make_reader", lambda: r)
    return r


@pytest.fixture
def k3_on(monkeypatch):
    for k in ("k3_server_url", "k3_acct_id", "k3_username", "k3_app_id", "k3_app_secret"):
        monkeypatch.setattr(settings, k, "x")


def _line_of(item_id):
    async def _q():
        async with dbmod.SessionLocal() as db:
            return await db.scalar(select(LedgerLine).where(LedgerLine.req_item_id == item_id))

    return asyncio.run(_q())


def _claimed_req(api, ref, **kw):
    req = make_req(api, ref, **kw)
    api.ok(api.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    api.ok(api.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    return req


def test_pulled_doc_creates_line_and_user_signs_directly(org, ref, reader):
    req = _claimed_req(org, ref)
    reader.rows = [_ll("QTCK-0001", f"研发领料 {req['no']}", [{"material_code": "M-CABLE", "qty": 10, "unit_price": 2.5}])]

    assert org.post("a1", "/api/erp/docs/sync").status_code == 403
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st["created"], st["auto_bound"], st["mode"]) == (1, 1, "full")

    line = _line_of(req["items"][0]["id"])
    assert line is not None and line.qty == Decimal("10") and line.unit_price == Decimal("2.5")
    assert line.issued_by is None and line.self_issue is False  # 系统生成，接单人不作为手工绑定人
    async def _doc_source():
        async with dbmod.SessionLocal() as db:
            return (await db.scalar(select(ErpDoc).where(ErpDoc.no == "QTCK-0001"))).source

    assert asyncio.run(_doc_source()) == "API"
    assert any(t["kind"] == "SIGN" for t in org.ok(org.get("a1", "/api/todos")))
    out = org.ok(org.post("a1", f"/api/lines/{line.id}/sign", {"photos": [org.photo("a1")]}))
    assert out["status"] == "S1"

    # 再拉一次：增量、没有变化、不重复生成
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st["unchanged"], st["auto_bound"], st["mode"]) == (1, 0, "incremental")
    assert reader.calls[1] == datetime(2026, 11, 2, 9, 20)  # 水位往前回退 10 分钟
    st = org.ok(org.get("keeper", "/api/erp/docs/sync/status"))
    assert st["watermark"] == "2026-11-02T09:30:00"


def test_unposted_then_posted_and_changed_in_erp(org, ref, reader):
    req = _claimed_req(org, ref)
    # 未作废的创建 A 态可自动绑定，但不派签收待办且不可签收。
    reader.rows = [_ll("QTCK-0002", req["no"], [{"material_code": "M-CABLE", "qty": 8, "unit_price": 2.5}],
                       erp_doc_status="A")]
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st["created"], st["auto_bound"]) == (1, 1)
    line = _line_of(req["items"][0]["id"])
    assert line is not None and line.qty == Decimal("8")
    assert not any(t["kind"] == "SIGN" for t in org.ok(org.get("a1", "/api/todos")))
    assert org.post("a1", f"/api/lines/{line.id}/sign", {"photos": [org.photo("a1")]}).status_code == 400

    # 金蝶审核通过：自动派签收待办，可签收；对账专员尚未点过账也不影响签收
    reader.rows = [_ll("QTCK-0002", req["no"], [{"material_code": "M-CABLE", "qty": 8, "unit_price": 2.5}],
                       erp_doc_status="C", modified=datetime(2026, 11, 2, 9, 40))]
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st["updated"], st["auto_bound"]) == (1, 0)
    assert any(t["kind"] == "SIGN" for t in org.ok(org.get("a1", "/api/todos")))
    org.ok(org.post("a1", f"/api/lines/{line.id}/sign", {"photos": [org.photo("a1")]}))

    # 生成领用行后金蝶又改数量：镜像跟着改，对账标出数量未平
    reader.rows = [_ll("QTCK-0002", req["no"], [{"material_code": "M-CABLE", "qty": 9, "unit_price": 2.5}],
                       erp_doc_status="C", modified=datetime(2026, 11, 2, 9, 50))]
    org.ok(org.post("keeper", "/api/erp/docs/sync"))
    recons = org.ok(org.get("fin", "/api/recon/docs?period=2026-11"))
    rec = next(d for d in recons if d["erp_doc_no"] == "QTCK-0002")
    assert rec["check_status"] == "QTY_MISMATCH" and rec["qty_ok"] is False

    # 金蝶删掉这一行：镜像数量置 0，对账出差异
    reader.rows = [_ll("QTCK-0002", req["no"], [], erp_doc_status="C", modified=datetime(2026, 11, 2, 10, 0))]
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert st["updated"] == 1
    async def _line_qty():
        async with dbmod.SessionLocal() as db:
            return (await db.scalar(select(ErpLine).where(ErpLine.id == line.erp_line_id))).qty

    assert asyncio.run(_line_qty()) == 0
    rec = org.ok(org.get("fin", "/api/recon/docs?period=2026-11"))[0]
    assert rec["erp_doc_no"] == "QTCK-0002" and rec["check_status"] == "QTY_MISMATCH"


def test_reduced_erp_line_does_not_free_issued_quantity_until_unbound(org, ref, reader):
    """申请 10 已开 6，金蝶将 6 改为 2 时不能自动补 8，也不能手工超开。"""
    req = _claimed_req(org, ref, qty=10)
    item_id = req["items"][0]["id"]
    original = _ll("LL-ORI", req["no"], [{"material_code": "M-CABLE", "qty": 6}])
    reader.rows = [original]
    assert org.ok(org.post("keeper", "/api/erp/docs/sync"))["auto_bound"] == 1
    line = _line_of(item_id)

    original["lines"][0]["qty"] = 2
    reader.rows = [original, _ll("LL-EXTRA", req["no"], [{"material_code": "M-CABLE", "qty": 8}])]
    assert org.ok(org.post("keeper", "/api/erp/docs/sync"))["auto_bound"] == 0
    queue = "/api/requisitions?scope=issue&pending_only=true"
    item = org.ok(org.get("keeper", queue))[0]["items"][0]
    assert (item["issued_qty"], item["remaining_qty"], item["max_remaining_qty"]) == ("6", "4", "4")
    assert org.ok(org.get("keeper", "/api/erp/suggestions")) == []
    doc = org.ok(org.get("keeper", "/api/erp/docs?exact_no=LL-EXTRA"))[0]
    result = org.post("keeper", "/api/erp/bind", {"req_item_id": item_id, "erp_line_id": doc["lines"][0]["id"]})
    assert result.status_code == 400 and "超过" in result.json()["detail"]

    # 只补足可开量时应移出队列。撤销旧绑定后才能释放原先占用的 6。
    extra = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 4}])
    org.ok(org.post("keeper", "/api/erp/bind-batch", {"items": [
        {"req_item_id": item_id, "erp_line_id": extra["lines"][0]["id"], "expected_qty": "4"}
    ]}))
    assert org.ok(org.get("keeper", queue)) == []
    org.ok(org.post("keeper", f"/api/erp/unbind/{line.id}", {"reason": "金蝶改量"}))
    assert org.ok(org.get("keeper", queue))[0]["items"][0]["remaining_qty"] == "6"


def test_waits_for_approval_and_claim_before_binding_existing_doc(org, ref, reader):
    pending = make_req(org, ref)
    reader.rows = [_ll("QTCK-0003", pending["no"], [{"material_code": "M-CABLE", "qty": 10}])]
    assert org.ok(org.post("keeper", "/api/erp/docs/sync"))["auto_bound"] == 0  # 申请还没审核
    assert org.ok(org.get("fin", "/api/recon/docs")) == []
    org.ok(org.post("lead_a", f"/api/requisitions/{pending['id']}/decide", {"approve": True}))
    assert org.ok(org.post("keeper", "/api/erp/docs/sync"))["auto_bound"] == 0  # 已审但未接单
    assert org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))["auto_bound"] == 0
    assert _line_of(pending["items"][0]["id"]) is None
    assert org.ok(org.get("fin", "/api/recon/docs")) == []
    org.ok(org.post("keeper", f"/api/requisitions/{pending['id']}/issue-claim"))
    out = org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert out["auto_bound"] == 1  # 已接单后，下一次巡检自动生成
    assert _line_of(pending["items"][0]["id"]) is not None
    recs = org.ok(org.get("fin", "/api/recon/docs?skip_sync=true"))
    assert [(r["erp_doc_no"], r["req_nos"]) for r in recs] == [("QTCK-0003", [pending["no"]])]


def test_auto_bind_skips_ambiguous_items(org, ref, reader):
    # 同一申请里同一物料两条明细：对不上唯一一条，留给领料专员手工绑定
    two = _claimed_req(org, ref, items=[{"material_id": ref.material("M-CABLE"), "qty": 5},
                                        {"material_id": ref.material("M-CABLE"), "qty": 5}])
    reader.rows = [_ll("QTCK-0004", two["no"], [{"material_code": "M-CABLE", "qty": 5}])]
    assert org.ok(org.post("keeper", "/api/erp/docs/sync"))["auto_bound"] == 0
    sug = org.ok(org.get("keeper", "/api/erp/suggestions"))
    assert {s["req_item_id"] for s in sug} == {it["id"] for it in two["items"]}


def test_released_request_stays_in_matching_but_cannot_auto_bind(org, ref, reader):
    first = _claimed_req(org, ref)
    other = _claimed_req(org, ref)
    org.ok(org.post("keeper", f"/api/requisitions/{other['id']}/issue-release"))
    rows = [{"material_code": "M-CABLE", "qty": 5}]
    reader.rows = [
        _ll("QTCK-RELEASED", other["no"], rows),
        _ll("QTCK-SHARED", f"{first['no']} {other['no']}", rows),
    ]
    assert org.ok(org.post("keeper", "/api/erp/docs/sync"))["auto_bound"] == 0
    sugs = org.ok(org.get("keeper", "/api/erp/suggestions"))
    assert {s["req_id"] for s in sugs if s["erp_doc_no"] == "QTCK-SHARED"} == {first["id"], other["id"]}
    assert org.ok(org.get("a1", "/api/lines")) == []


def test_manual_doc_is_not_auto_bound(org, ref):
    req = _claimed_req(org, ref)
    erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"])  # 手工录入
    assert org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))["auto_bound"] == 0
    assert _line_of(req["items"][0]["id"]) is None


def test_quarter_sync_skips_until_forms_confirmed_and_reports_errors(org, ref, reader, k3_on):
    def admin_fail_todos():
        async def _q():
            async with dbmod.SessionLocal() as db:
                admin = await db.scalar(select(User).where(User.username == "admin"))
                return list((await db.scalars(select(Todo).where(Todo.user_id == admin.id, Todo.kind == "SYNC_FAIL"))).all())

        return asyncio.run(_q())

    reader.error = NotImplementedError("金蝶单据表单尚未确认，暂不能自动拉取单据")
    out = org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert "尚未确认" in out["doc_sync"]["skipped"] and not admin_fail_todos()
    r = org.post("keeper", "/api/erp/docs/sync")
    assert r.status_code == 400 and "尚未确认" in r.json()["detail"]

    reader.error = RuntimeError("连接超时")
    out = org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert "连接超时" in out["doc_sync"]["error"] and len(admin_fail_todos()) == 1

    # 单张单据有问题（物料编码不存在）：跳过这张、其他照常，派待办
    req = _claimed_req(org, ref)
    reader.error = None
    reader.rows = [_ll("QTCK-0006", "", [{"material_code": "NOPE", "qty": 1}]),
                   _ll("QTCK-0007", req["no"], [{"material_code": "M-CABLE", "qty": 10}])]
    out = org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert out["doc_sync"]["created"] == 1 and out["doc_sync"]["auto_bound"] == 1
    assert "QTCK-0006" in out["doc_sync"]["errors"][0]
    assert any("QTCK-0006" in t["title"] for t in org.ok(org.get("keeper", "/api/todos")))


def test_closed_month_change_is_not_applied(org, ref, reader):
    req = _claimed_req(org, ref, qty=5)
    reader.rows = [_ll("QTCK-0008", req["no"], [{"material_code": "M-CABLE", "qty": 5}])]
    assert org.ok(org.post("keeper", "/api/erp/docs/sync"))["auto_bound"] == 1
    clock.set_now(datetime(2026, 12, 2, 10, 0))
    # 逐单关账前不能月末总关账
    r_unclosed = org.post("fin", "/api/recon/close/2026-11")
    assert r_unclosed.status_code == 400 and "未逐单关账" in r_unclosed.json()["detail"]
    rec_q = next(d for d in org.ok(org.get("fin", "/api/recon/docs?period=2026-11")) if d["erp_doc_no"] == "QTCK-0008")
    org.ok(org.post("fin", f"/api/recon/docs/{rec_q['id']}/close"))
    org.ok(org.post("fin", "/api/recon/close/2026-11"))
    reader.rows = [_ll("QTCK-0008", req["no"], [{"material_code": "M-CABLE", "qty": 7}], modified=clock.now())]
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert st["updated"] == 0 and "已关账" in st["errors"][0]


def test_last_result_excludes_error_details_and_keeps_watermark_on_all_errors(org, ref, reader):
    """大批量单据同步报错时，job:k3_docs 的 last_result 只存汇总计数（不写错误列表），且全部失败不推进水位。"""
    reader.rows = [_ll(f"QTCK-ERR-{i:04d}", "", [{"material_code": "NOPE", "qty": 1}]) for i in range(1500)]
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert st["fetched"] == 1500 and st["created"] == 0 and st["error_count"] == 1500
    status = org.ok(org.get("keeper", "/api/erp/docs/sync/status"))
    assert "errors" not in status["last_result"] and status["last_result"]["error_count"] == 1500
    assert status["watermark"] is None  # 全部失败，不推进水位，物料补齐后下次仍能全量补拉
    keeper_todos = [t for t in org.ok(org.get("keeper", "/api/todos")) if t["kind"] == "SYNC_FAIL"]
    assert len(keeper_todos) == 1 and "1500 张" in keeper_todos[0]["title"]


def test_tick_syncs_materials_before_docs(org, reader, k3_on, monkeypatch):
    from app.db.models import Material
    from app.modules.master.services import master_sync
    from app.modules.ops.services import jobs

    async def _clear_mats():
        async with dbmod.SessionLocal() as db:
            await db.execute(delete(Material))
            await db.commit()

    asyncio.run(_clear_mats())

    # 每日首次 tick 先同步物料再同步单据，单据一次即可入库
    class FakeMatReader:
        def fetch_materials(self, since=None):
            return [{"code": "M-NEW", "name": "新物料", "spec": "", "unit": "米", "category": None,
                     "erp_id": 1, "forbidden": False, "modified_at": datetime(2026, 11, 2, 9, 0)}]

    monkeypatch.setattr(master_sync, "make_reader", lambda: FakeMatReader())
    reader.rows = [_ll("QTCK-FIRST", "", [{"material_code": "M-NEW", "qty": 5}])]

    async def _run_tick():
        async with dbmod.SessionLocal() as db:
            res = await jobs.tick(db)
            await db.commit()
            return res

    tk = asyncio.run(_run_tick())
    assert tk["daily"]["material_sync"]["created"] == 1
    assert tk["quarter_hour"]["doc_sync"]["created"] == 1 and tk["quarter_hour"]["doc_sync"]["error_count"] == 0


def test_doc_sync_auto_backfills_missing_and_forbidden_materials_on_empty_db(org, ref, monkeypatch):
    """空库或白天新增物料场景：直接同步领料单时自动按缺失编码回查金蝶补齐物料（含已禁用历史物料，建入后置停用）。"""
    from app.db.models import Material

    async def _clear_mats2():
        async with dbmod.SessionLocal() as db:
            await db.execute(delete(Material))
            await db.commit()

    asyncio.run(_clear_mats2())

    class BackfillReader:
        def __init__(self):
            self.code_calls = []

        def fetch_docs(self, since=None):
            return [
                _ll("QTCK-AUTO-1", "", [{"material_code": "M-FRESH", "qty": 10}, {"material_code": "M-OLD-DIS", "qty": 2}]),
                _ll("QTCK-AUTO-2", "", [{"material_code": "M-FRESH", "qty": 5}]),
            ]

        def fetch_materials_by_codes(self, codes):
            self.code_calls.append(codes)
            return [
                {"code": "M-FRESH", "name": "当日新物料", "spec": "S1", "unit": "米", "category": "光缆",
                 "erp_id": 101, "forbidden": False, "modified_at": datetime(2026, 11, 2, 9, 0)},
                {"code": "M-OLD-DIS", "name": "已禁用老物料", "spec": "S2", "unit": "个", "category": "旧料",
                 "erp_id": 102, "forbidden": True, "modified_at": datetime(2026, 11, 1, 8, 0)},
            ]

    r = BackfillReader()
    monkeypatch.setattr(doc_sync, "make_reader", lambda: r)
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st["fetched"], st["created"], st["error_count"], st["materials_created"]) == (2, 2, 0, 2)
    assert r.code_calls == [["M-FRESH", "M-OLD-DIS"]]

    async def _check_mats():
        async with dbmod.SessionLocal() as db:
            fresh = await db.scalar(select(Material).where(Material.code == "M-FRESH"))
            dis = await db.scalar(select(Material).where(Material.code == "M-OLD-DIS"))
            return fresh, dis

    fresh, dis = asyncio.run(_check_mats())
    assert fresh is not None and fresh.active is True
    assert dis is not None and dis.active is False  # 已禁用物料保留单据引用，但不能新申请

    # 已禁用物料仍不允许新建申请
    res = org.post("a1", "/api/requisitions", {
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "测试禁用料",
        "expected_return": "2026-11-20", "items": [{"material_id": dis.id, "qty": 1}],
    })
    assert res.status_code == 400 and "禁用" in res.json()["detail"]


def test_partial_failure_watermark_does_not_skip_failed_doc(org, ref, reader):
    """同批次部分成功、部分失败时，水位不越过最早的失败单据；问题解决后下一次增量能自动补回。"""
    reader.rows = [
        _ll("QTCK-OK-1", "", [{"material_code": "M-CABLE", "qty": 1}], modified=datetime(2026, 11, 2, 9, 0)),
        _ll("QTCK-BAD", "", [{"material_code": "M-LATER", "qty": 2}], modified=datetime(2026, 11, 2, 9, 10)),
        _ll("QTCK-OK-2", "", [{"material_code": "M-CABLE", "qty": 3}], modified=datetime(2026, 11, 2, 9, 40)),
    ]
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st["created"], st["error_count"]) == (2, 1)
    # 水位停在最早失败单之前（09:00），绝不越过 09:10 跳到 09:40
    status = org.ok(org.get("keeper", "/api/erp/docs/sync/status"))
    assert status["watermark"] == "2026-11-02T09:00:00"

    # 补齐物料后再次增量同步：since = 08:50，自动覆盖 09:10 的失败单并把水位推进到 09:40
    org.ok(org.post("admin", "/api/materials", {"code": "M-LATER", "name": "后补物料", "unit": "个"}))
    st2 = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st2["created"], st2["error_count"]) == (1, 0)
    assert reader.calls[1] == datetime(2026, 11, 2, 8, 50)
    assert org.ok(org.get("keeper", "/api/erp/docs/sync/status"))["watermark"] == "2026-11-02T09:40:00"


def test_tick_commits_material_sync_before_doc_sync_error(org, reader, k3_on, monkeypatch):
    """tick() 按步骤独立提交：即使后续单据同步异常失败，已完成的物料同步依然已落库可见且 daily 标记正常记录。"""
    from app.db.models import Material
    from app.modules.master.services import master_sync
    from app.modules.ops.services import jobs

    class FakeMatReader:
        async def iter_material_pages(self, since=None):
            yield [{"code": "M-STEP-COMMIT", "name": "分步提交料", "spec": "", "unit": "个", "category": None,
                    "erp_id": 9001, "forbidden": False, "modified_at": datetime(2026, 11, 2, 9, 0)}]

    monkeypatch.setattr(master_sync, "make_reader", lambda: FakeMatReader())
    reader.error = RuntimeError("模拟金蝶单据接口抖动")

    async def _run_tick():
        async with dbmod.SessionLocal() as db:
            res = await jobs.tick(db)
            await db.commit()
            return res

    tk = asyncio.run(_run_tick())
    assert tk["daily"]["material_sync"]["created"] == 1
    assert "模拟金蝶单据接口抖动" in tk["quarter_hour"]["doc_sync"]["error"]

    async def _check():
        async with dbmod.SessionLocal() as db:
            m = await db.scalar(select(Material).where(Material.code == "M-STEP-COMMIT"))
            assert m is not None and m.name == "分步提交料"
            # 第二次 tick 同一天不再重复触发 daily
            res2 = await jobs.tick(db)
            assert "daily" not in res2

    asyncio.run(_check())


def test_batch_apply_docs_handles_duplicate_no_errors_and_unchanged_resync(org, ref, reader):
    """批量入库同时支持同批次重复单号更新、异常单跳过隔离、以及二次全量重同步走零修改快速通道。"""
    reader.rows = [
        _ll("QTCK-B-001", "初版", [{"material_code": "M-CABLE", "qty": 3, "unit_price": 4.2}],
            modified=datetime(2026, 11, 2, 9, 10)),
        _ll("QTCK-B-BAD", "缺料", [{"material_code": "NO-SUCH-MAT", "qty": 1}],
            modified=datetime(2026, 11, 2, 9, 15)),
        _ll("QTCK-B-001", "同批修订", [{"material_code": "M-CABLE", "qty": 5, "unit_price": 4.2}],
            modified=datetime(2026, 11, 2, 9, 20)),
        _ll("QTCK-B-002", "", [{"material_code": "M-MPO", "qty": 2}],
            modified=datetime(2026, 11, 2, 9, 25)),
    ]
    st = org.ok(org.post("keeper", "/api/erp/docs/sync"))
    assert (st["created"], st["updated"], st["error_count"]) == (2, 1, 1)

    # 去掉异常单再次全量重同步：已有两张单均应命中 unchanged 快速路径
    reader.rows = [
        _ll("QTCK-B-001", "同批修订", [{"material_code": "M-CABLE", "qty": 5, "unit_price": 4.2}],
            modified=datetime(2026, 11, 2, 9, 20)),
        _ll("QTCK-B-002", "", [{"material_code": "M-MPO", "qty": 2}],
            modified=datetime(2026, 11, 2, 9, 25)),
    ]
    st2 = org.ok(org.post("keeper", "/api/erp/docs/sync?full=true"))
    assert (st2["created"], st2["updated"], st2["unchanged"], st2["error_count"]) == (0, 0, 2, 0)

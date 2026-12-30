"""漏绑催办独立于 ERP 全量底账和正式对账。"""
import asyncio
from datetime import timedelta

from sqlalchemy import select

from app import db as dbmod
from app.core import clock
from app.core.config import settings
from app.db.models import Todo
from app.modules.erp import api as erp
from app.modules.ops.services import jobs, todo_sweep

from .helpers import make_req


async def _mirror(db, no, *, remark="", bill_type="标准其他出库单", source="API", status="C", cancel="A", count=1):
    doc = await erp.save_doc(db, None, {
        "no": no, "doc_type": "LL", "erp_doc_status": status, "erp_cancel_status": cancel,
        "remark": remark, "erp_bill_type": bill_type,
        "lines": [{"material_code": "M-CABLE", "qty": 2} for _ in range(count)],
    }, source=source)
    return [line.id for line in doc.lines]


def test_unbound_reminders_require_a_business_link(org, ref, monkeypatch):
    monkeypatch.setattr(settings, "k3_ll_bill_types", [])
    pending = make_req(org, ref)
    approved = make_req(org, ref)
    org.ok(org.post("lead_a", f"/api/requisitions/{approved['id']}/decide", {"approve": True}))
    rejected = make_req(org, ref)
    org.ok(org.post("lead_a", f"/api/requisitions/{rejected['id']}/decide", {"approve": False, "note": "错误申请"}))

    async def check():
        async with dbmod.SessionLocal() as db:
            expected = [
                *await _mirror(db, "RD", bill_type="研发测试其他出库单"),
                *await _mirror(db, "CUSTOMER", bill_type="客供领料其他出库单"),
                *await _mirror(db, "PENDING", remark=f"领料{pending['no']}"),
                *await _mirror(db, "APPROVED", remark=f"合单 {rejected['no']} / {approved['no']}"),
            ]
            custom = await _mirror(db, "CUSTOM", bill_type="试制出库")
            await _mirror(db, "OTHER")
            await _mirror(db, "SIMILAR", remark=pending["no"] + "9")
            await _mirror(db, "MISSING", remark="REQ-20261102-9999")
            await _mirror(db, "REJECTED", remark=rejected["no"])
            await _mirror(db, "HISTORY", source="API_REF", bill_type="研发测试其他出库单")
            await _mirror(db, "VOID", cancel="B", remark=pending["no"])
            await _mirror(db, "DRAFT", status="A", remark=approved["no"])
            assert await jobs._unbound(db) == 0
            clock.set_now(clock.now() + timedelta(hours=25))
            assert await jobs._unbound(db) == len(expected)
            assert await jobs._unbound(db) == 0
            open_refs = select(Todo.ref_id).where(Todo.kind == "ERP_UNBOUND", Todo.state == "OPEN")
            assert set(await db.scalars(open_refs)) == set(expected)

            monkeypatch.setattr(settings, "k3_ll_bill_types", ["试制出库"])
            assert await jobs._unbound(db) == 1
            await todo_sweep.sweep(db)
            assert set(await db.scalars(open_refs)) == {*custom, *expected[2:]}
            await db.commit()

    asyncio.run(check())
    assert org.ok(org.get("fin", "/api/recon/docs")) == []
    unbound = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNBOUND&page=1&page_size=50"))
    assert unbound["total"] == 12


def test_partial_binding_prompts_only_for_remaining_line(org, ref):
    req = make_req(org, ref, qty=4)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))

    async def create():
        async with dbmod.SessionLocal() as db:
            ids = await _mirror(db, "PARTIAL", count=2)
            await db.commit()
            return ids

    first, second = asyncio.run(create())
    clock.set_now(clock.now() + timedelta(hours=25))
    for line_id, expected in ((first, [second]), (second, [])):
        org.ok(org.post("keeper", "/api/erp/bind", {
            "req_item_id": req["items"][0]["id"], "erp_line_id": line_id, "expected_qty": 2,
        }))
        org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
        alerts = [t["ref_id"] for t in org.ok(org.get("keeper", "/api/todos")) if t["kind"] == "ERP_UNBOUND"]
        assert alerts == expected
        doc, = org.ok(org.get("fin", "/api/recon/docs"))
        assert doc["check_status"] == ("QTY_MISMATCH" if expected else "IN_USE")


def test_period_close_retires_unbound_reminders_but_preserves_search(org):
    async def create():
        async with dbmod.SessionLocal() as db:
            await _mirror(db, "EMERGENCY", source="IMPORT")
            await db.commit()

    asyncio.run(create())
    clock.set_now(clock.now() + timedelta(hours=25))
    assert org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))["unbound"] == 1
    clock.set_now(clock.now() + timedelta(days=30))
    org.ok(org.post("fin", "/api/recon/close/2026-11"))
    result = org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert result["unbound"] == 0
    assert not any(t["kind"] == "ERP_UNBOUND" for t in org.ok(org.get("keeper", "/api/todos")))
    docs = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNBOUND"))
    assert [d["no"] for d in docs] == ["EMERGENCY"]


def test_stale_unbound_and_escalations_retired_before_retry(org, ref, monkeypatch):
    keeper = ref.user("keeper")
    observed = []

    async def inspect_retry(db):
        observed.extend((await db.execute(select(Todo.state, Todo.push_state).where(
            Todo.ref_type == "erpline",
        ).order_by(Todo.id))).all())

    monkeypatch.setattr(jobs.wecom, "retry_pending", inspect_retry)

    async def check():
        async with dbmod.SessionLocal() as db:
            line_id, = await _mirror(db, "OTHER")
            for kind, title, level, push in (
                ("ERP_UNBOUND", "补登", 1, "PENDING"),
                ("ERP_UNBOUND", "【二级】补登", 2, "SENT"),
                ("NOTICE", "【三级挂账】补登", 1, "WAIT"),
                ("NOTICE", "业务提醒", 1, None),
            ):
                db.add(Todo(user_id=keeper, ref_type="erpline", ref_id=line_id, kind=kind,
                            title=title, level=level, is_notice=kind == "NOTICE", push_state=push))
            await db.commit()
            clock.set_now(clock.now() + timedelta(days=4))
            result = await jobs.quarter_hour(db)
            assert result["unbound"] == 0
            assert result["todo_l2"] == result["todo_l3"] == 0

    asyncio.run(check())
    assert observed == [("DONE", None), ("DONE", "SENT"), ("DONE", None), ("OPEN", None)]

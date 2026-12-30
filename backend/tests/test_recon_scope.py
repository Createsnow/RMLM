"""申请和出库绑定共同决定正式对账范围，保留原有人工处理历史。"""
import asyncio
from datetime import datetime

from sqlalchemy import insert, select

from app import db as dbmod
from app.core import clock
from app.db.models import DocRecon, ErpDoc, ErpLine, LedgerLine, Todo
from app.modules.erp import api as erp
from app.modules.recon import api as recon
from app.platform.common import close_todos_bulk, kv_list

from .helpers import erp_doc, issue, make_req
from .recon_helpers import partial_issue


def test_first_binding_includes_linked_returns_but_not_other_mirrors(org, ref):
    req = make_req(org, ref, qty=4)
    row = {"material_code": "M-CABLE", "qty": 4}
    doc = erp_doc(org, "AB", [row], remark=req["no"])
    linked = erp_doc(org, "TL", [{**row, "src_bill_no": doc["no"]}])
    erp_doc(org, "TL", [row])
    erp_doc(org, "LL", [row], erp_doc_status="A")
    erp_doc(org, "LL", [row], erp_cancel_status="B")
    assert org.ok(org.get("fin", "/api/recon/docs")) == []
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    assert org.ok(org.post("keeper", "/api/recon/run")) == {"checked": 0, "created": 0, "issues": 0}
    assert not any(t["kind"] == "RECON_CONFIRM" for t in org.ok(org.get("keeper", "/api/todos")))

    org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
        "expected_qty": doc["lines"][0]["qty"],
    }))
    rec, = org.ok(org.get("fin", "/api/recon/docs"))
    assert rec["erp_doc_id"] == doc["id"] and rec["req_ids"] == [req["id"]]
    assert [td["doc_id"] for td in rec["in_docs"]] == [linked["id"]]
    assert rec["check_status"] == "UNALLOCATED"


def test_unbind_last_line_retires_tasks_then_rebind_reuses_pending_snapshot(org, ref):
    doc = partial_issue(org, ref)
    rec, = org.ok(org.get("fin", "/api/recon/docs"))
    assert rec["check_status"] == "UNBOUND"
    org.ok(org.post("keeper", f"/api/erp/unbind/{doc['_line']['id']}", {"reason": "错绑撤回"}))
    assert org.ok(org.get("fin", "/api/recon/docs?skip_sync=true")) == []
    assert org.ok(org.get("fin", "/api/recon/summary"))["docs"] == 0
    assert not any(t["kind"] == "RECON_CONFIRM" for t in org.ok(org.get("keeper", "/api/todos")))
    for user, action in [("keeper", "claim"), ("keeper", "confirm"), ("fin", "close")]:
        assert org.post(user, f"/api/recon/docs/{rec['id']}/{action}").status_code == 400

    org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": doc["_req"]["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
        "expected_qty": doc["lines"][0]["qty"],
    }))
    restored, = org.ok(org.get("fin", "/api/recon/docs"))
    assert restored["id"] == rec["id"] and restored["check_status"] == "UNBOUND"
    assert [t["ref_id"] for t in org.ok(org.get("keeper", "/api/todos")) if t["kind"] == "RECON_CONFIRM"] == [rec["id"]]


def test_zeroed_bound_entry_and_invalid_root_scope(org, ref):
    line = issue(org, ref, qty=3, sign=False)

    async def change_binding(**values):
        async with dbmod.SessionLocal() as db:
            doc = await db.get(ErpDoc, line["_doc"]["id"])
            doc.source = "API_REF"
            entry = await db.get(ErpLine, line["_doc"]["lines"][0]["id"])
            entry.qty = 0
            root = await db.get(LedgerLine, line["id"])
            for key, value in values.items():
                setattr(root, key, value)
            await db.commit()

    # 被金蝶删除的行在本地仍有有效绑定，旧申请和领用量应保留在异常详情里。
    asyncio.run(change_binding())
    rec, = org.ok(org.get("fin", "/api/recon/docs"))
    assert rec["check_status"] == "QTY_MISMATCH" and rec["req_ids"] == [line["_req"]["id"]]
    assert rec["materials"][0]["out_qty"] == "0" and rec["materials"][0]["bound_qty"] == "3"
    for values in ({"voided": True}, {"voided": False, "level": 2}, {"level": 1, "requisition_id": 999999}):
        asyncio.run(change_binding(**values))
        assert org.ok(org.get("fin", "/api/recon/docs")) == []


def test_repeated_rebinding_preserves_prior_decisions_without_carrying_them_over(org, ref):
    line = issue(org, ref, qty=3, sign=False)
    rec, = org.ok(org.get("fin", "/api/recon/docs"))
    binding = {
        "req_item_id": line["_req"]["items"][0]["id"], "erp_line_id": line["_doc"]["lines"][0]["id"],
        "expected_qty": line["_doc"]["lines"][0]["qty"],
    }
    for note in ("第一次", "第二次"):
        org.ok(org.post("keeper", f"/api/recon/docs/{rec['id']}/confirm", {"note": note}))
        org.ok(org.post("fin", f"/api/recon/docs/{rec['id']}/close", {"note": note}))
        org.ok(org.post("keeper", f"/api/erp/unbind/{line['id']}", {"reason": "重新核对"}))
        assert org.ok(org.get("fin", "/api/recon/docs")) == []
        line = org.ok(org.post("keeper", "/api/erp/bind", binding))
        fresh, = org.ok(org.get("fin", "/api/recon/docs"))
        assert fresh["state"] == "PENDING"
        assert not fresh["closed_at"] and not fresh["confirmed_at"]
        assert not fresh["close_note"] and not fresh["confirm_note"]

    async def check_archive():
        async with dbmod.SessionLocal() as db:
            archived = await kv_list(db, f"recon_archive:{rec['id']}:")
            assert {(r["state"], r["confirm_note"], r["close_note"]) for r in archived.values()} == {
                ("CLOSED", "第一次", "第一次"), ("CLOSED", "第二次", "第二次")
            }

    asyncio.run(check_archive())


def test_unbound_erp_mirror_does_not_block_month_end_or_allow_late_binding(org, ref):
    req = make_req(org, ref, qty=3)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))

    async def seed():
        async with dbmod.SessionLocal() as db:
            doc = await erp.save_doc(db, None, {
                "no": "LL-OUT-OF-SCOPE", "doc_type": "LL", "remark": req["no"],
                "erp_doc_status": "C", "erp_cancel_status": "A",
                "lines": [{"material_code": "M-CABLE", "qty": 3}],
            }, source="API")
            await db.commit()
            return doc.lines[0].id

    entry_id = asyncio.run(seed())
    assert org.ok(org.get("keeper", "/api/erp/suggestions"))
    clock.set_now(datetime(2026, 12, 2, 9))
    org.ok(org.post("fin", "/api/recon/close/2026-11"))
    assert org.ok(org.get("keeper", "/api/erp/suggestions")) == []
    mirror, = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNBOUND"))
    assert mirror["period_closed"] and mirror["no"] == "LL-OUT-OF-SCOPE"
    queue = org.ok(org.get("keeper", "/api/erp/docs?unbound_only=true&exclude_closed=true&page=1"))
    assert queue["items"] == [] and queue["total"] == 0
    result = org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": entry_id, "expected_qty": mirror["lines"][0]["qty"],
    })
    assert result.status_code == 400 and "已关账" in result.json()["detail"]

    async def check_auto():
        async with dbmod.SessionLocal() as db:
            assert await erp.auto_bind(db) == 0

    asyncio.run(check_auto())
    assert org.ok(org.get("fin", "/api/recon/docs")) == []


def test_old_snapshots_retained_but_excluded_from_writes_and_period_close(org, ref):
    """模拟切换前已确认、已关账及仅剩三级通知的未绑定单。"""
    row = {"material_code": "M-CABLE", "qty": 3}
    docs = [erp_doc(org, typ, [row]) for typ in ("LL", "LL", "TL")]
    keeper_id, fin_id = ref.user("keeper"), ref.user("fin")

    async def history():
        async with dbmod.SessionLocal() as db:
            ids = []
            for doc, state in zip(docs, ("CONFIRMED", "CLOSED", "PENDING")):
                rec = DocRecon(erp_doc_id=doc["id"], erp_doc_no=doc["no"], doc_type=doc["doc_type"],
                               period="2026-11", state=state, owner_id=keeper_id, claimed_at=clock.now(),
                               issue_count=1)
                if state == "CONFIRMED":
                    rec.confirmed_by, rec.confirmed_at, rec.confirm_note = keeper_id, clock.now(), "原确认"
                if state == "CLOSED":
                    rec.closed_by, rec.closed_at, rec.close_note = fin_id, clock.now(), "原关账"
                db.add(rec)
                await db.flush()
                ids.append(rec.id)
            db.add_all([
                Todo(user_id=fin_id, ref_type="docrecon", ref_id=ids[0], kind="RECON_CLOSE",
                     title="待复核", push_state="PENDING"),
                Todo(user_id=keeper_id, ref_type="docrecon", ref_id=ids[1], kind="NOTICE",
                     title="关账通知", is_notice=True),
                Todo(user_id=fin_id, ref_type="docrecon", ref_id=ids[2], kind="NOTICE",
                     title="【三级挂账】单据对账异常", is_notice=True, push_state="WAIT"),
            ])
            await db.commit()
            return ids

    ids = asyncio.run(history())
    assert org.ok(org.get("fin", "/api/recon/summary?skip_sync=true"))["docs"] == 0
    assert org.ok(org.get("fin", "/api/recon/docs?skip_sync=true")) == []
    assert all(p["total_docs"] == 0 for p in org.ok(org.get("fin", "/api/recon/periods?skip_sync=true")))
    # 旧快照仍在库中，不能污染筛选、报表、企微预览或金蝶底账的业务标签。
    for state in ("HAS_DIFF", "RECON_CLOSED"):
        assert org.ok(org.get("keeper", f"/api/erp/docs?biz_state={state}")) == []
    mirror = org.ok(org.get("keeper", "/api/erp/docs"))
    assert len(mirror) == 3 and all(not d["recon_in_scope"] and not d["recon_state"] for d in mirror)
    dashboard = org.ok(org.get("head", "/api/reports/dashboard"))
    assert dashboard["counts"]["recon_open"] == dashboard["counts"]["recon_pending_close"] == 0
    assert dashboard["observe"]["recon_close_rate"] is None
    card = org.ok(org.get("admin", "/api/recon/card-push/settings"))
    assert card["open_diff_stats"]["total"] == card["pending_wait_count"] == 0
    preview = org.ok(org.post("admin", "/api/recon/card-push/preview", {}))
    assert preview["matched_diffs"] == 0

    async def check_retirement():
        async with dbmod.SessionLocal() as db:
            assert (await recon.retire_unmanaged_todos(db))["retired_docs"] == 2
            assert (await recon.retire_unmanaged_todos(db))["retired_docs"] == 0
            tasks = (await db.scalars(select(Todo).where(Todo.ref_type == "docrecon").order_by(Todo.id))).all()
            assert [(t.state, t.push_state) for t in tasks] == [("DONE", None), ("OPEN", None), ("DONE", None)]
            await db.commit()

    asyncio.run(check_retirement())
    assert org.post("keeper", f"/api/recon/docs/{ids[0]}/unconfirm").status_code == 400
    assert org.post("fin", f"/api/recon/docs/{ids[1]}/reopen").status_code == 400

    issue(org, ref, qty=3, sign=False)
    active, = org.ok(org.get("fin", "/api/recon/docs"))
    assert org.post("fin", "/api/recon/docs/close-batch", {"ids": [active["id"], ids[2]]}).status_code == 400
    clock.set_now(datetime(2026, 12, 2, 9))
    assert org.post("fin", "/api/recon/close/2026-11").status_code == 400
    org.ok(org.post("fin", f"/api/recon/docs/{active['id']}/close"))
    org.ok(org.post("fin", "/api/recon/close/2026-11"))
    month = next(p for p in org.ok(org.get("fin", "/api/recon/periods")) if p["period"] == "2026-11")
    assert month["closed"] and month["total_docs"] == 1 and month["issue_docs"] == 0

    async def check_history():
        async with dbmod.SessionLocal() as db:
            rows = (await db.scalars(select(DocRecon).where(DocRecon.id.in_(ids)).order_by(DocRecon.id))).all()
            assert [r.state for r in rows] == ["CONFIRMED", "CLOSED", "PENDING"]
            assert rows[0].confirm_note == "原确认" and rows[1].close_note == "原关账"
            assert rows[2].claimed_at and rows[2].owner_id == keeper_id

    asyncio.run(check_history())


def test_bulk_retirement_batches_references_and_notifications(org, ref, monkeypatch):
    keeper = ref.user("keeper")
    batches = []

    async def record_batch(db, ids):
        batches.append(ids)

    monkeypatch.setattr("app.platform.common.emit_todos_closed", record_batch)
    monkeypatch.setattr("app.platform.common._TODO_SCAN_SIZE", 500)

    async def check_batches():
        async with dbmod.SessionLocal() as db:
            refs = list(range(1, 502))
            kinds = ("RECON_CONFIRM", "RECON_CLOSE")
            await db.execute(insert(Todo), [
                dict(user_id=keeper, ref_type="docrecon", ref_id=rid, kind=kind, title=kind,
                     push_state="WAIT" if kind == "RECON_CONFIRM" else "SENT")
                for rid in refs for kind in kinds
            ])
            # 引用分批和主键分页都跨过 500 的边界。重复引用、重复执行不能重复触发企微销项。
            await close_todos_bulk(db, "docrecon", refs + refs, kinds)
            await close_todos_bulk(db, "docrecon", refs, kinds)
            rows = (await db.scalars(select(Todo).where(Todo.ref_type == "docrecon"))).all()
            assert len(rows) == 1002 and all(t.state == "DONE" and t.done_at for t in rows)
            assert {(t.kind, t.push_state) for t in rows} == {("RECON_CONFIRM", None), ("RECON_CLOSE", "SENT")}
            assert [len(batch) for batch in batches] == [500, 500, 2]
            assert {tid for batch in batches for tid in batch} == {t.id for t in rows}

    asyncio.run(check_batches())

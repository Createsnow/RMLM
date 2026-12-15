"""代码检查（2026-11）发现的问题的回归测试：对账差异卡死、冲销已分摊事件、未过账单据核销、
报废批次部分核销、同一行并发扣料、锁行无法解锁。"""
import asyncio
from datetime import datetime

from app.core import clock
from app import db as dbmod
from app.core.errors import BizError
from app.db.models import Event, LedgerLine, User
from app.modules.ledger.services import lineops

from .helpers import close_all_recon_docs, erp_doc, issue


def _recons(org):
    return org.ok(org.get("fin", "/api/recon/docs"))


def _event(org, line_id, etype):
    return [e for e in org.ok(org.get("a1", f"/api/lines/{line_id}"))["events"] if e["etype"] == etype][0]


def _reverse(org, event_id):
    rv = org.ok(org.post("keeper", "/api/reversals", {"event_id": event_id, "reason": "误登"}))
    org.ok(org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": True}))


def test_return_without_erp_diff_clears_after_reversal(org, ref):
    """退库登记未挂退库单标记 RETURN_NO_DOC；领料对账员冲销这次误登后异常清零，财务逐单关账后可月结。"""
    l1 = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/return", {"qty": 4}))
    clock.set_now(datetime(2026, 11, 10, 9, 0))
    org.ok(org.post("keeper", "/api/recon/run"))
    rec = next(d for d in _recons(org) if d["erp_doc_no"] == l1["_doc"]["no"])
    assert rec["check_status"] == "RETURN_NO_DOC" and rec["issue_count"] >= 1
    _reverse(org, _event(org, l1["id"], "RETURN")["id"])
    org.ok(org.post("keeper", "/api/recon/run"))
    rec2 = next(d for d in _recons(org) if d["erp_doc_no"] == l1["_doc"]["no"])
    assert rec2["check_status"] == "IN_USE" and rec2["issue_count"] == 0
    clock.set_now(datetime(2026, 12, 2, 9, 0))
    close_all_recon_docs(org, period="2026-11")
    org.ok(org.post("fin", "/api/recon/close/2026-11"))


def test_reversing_allocated_return_surfaces_diff_and_frees_doc(org, ref):
    """已挂退库单的退库被冲销：退库单变为未核销异常，单据行空出的数量可以重新分摊并自动恢复对平。"""
    l1 = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/return", {"qty": 4}))
    ev = _event(org, l1["id"], "RETURN")
    t1 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 4, "src_bill_no": l1["_doc"]["no"]}])
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": t1["id"], "event_ids": [ev["id"]]}))
    _reverse(org, ev["id"])
    org.ok(org.post("keeper", "/api/recon/run"))
    out = org.ok(org.get("a1", f"/api/lines/{l1['id']}"))
    assert out["balance"] == "10"
    rec = next(d for d in _recons(org) if d["erp_doc_no"] == l1["_doc"]["no"])
    assert rec["check_status"] == "UNALLOCATED" and rec["issue_count"] >= 1
    # 被冲销的事件不能再拿来分摊
    r = org.post("keeper", "/api/returns/allocate", {"erp_doc_id": t1["id"], "event_ids": [ev["id"]]})
    assert r.status_code == 400
    # 重新正确登记退库后，原退库单可以摊给新事件，核对自动恢复正常
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/return", {"qty": 4}))
    ev2 = [e for e in org.ok(org.get("a1", f"/api/lines/{l1['id']}"))["events"]
           if e["etype"] == "RETURN" and e["id"] != ev["id"]][0]
    res = org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": t1["id"], "event_ids": [ev2["id"]]}))
    assert res["allocations"] == 1 and not res["leftover"]
    rec2 = next(d for d in _recons(org) if d["erp_doc_no"] == l1["_doc"]["no"])
    assert rec2["check_status"] == "IN_USE" and rec2["issue_count"] == 0


def test_unposted_doc_cannot_be_allocated(org, ref):
    """金蝶未审核的退料单 / 报废单不能拿来核销，否则行会在金蝶还没审核生效时就结案。"""
    l1 = issue(org, ref, qty=4)
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/return", {"qty": 4}))
    ev = _event(org, l1["id"], "RETURN")
    t1 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 4}], erp_doc_status="A")
    r = org.post("keeper", "/api/returns/allocate", {"erp_doc_id": t1["id"], "event_ids": [ev["id"]]})
    assert r.status_code == 400 and "审核" in r.json()["detail"]
    assert org.ok(org.get("a1", f"/api/lines/{l1['id']}"))["status"] == "S6"
    org.ok(org.post("keeper", f"/api/erp/docs/{t1['id']}/erp-status", {"erp_doc_status": "C", "erp_cancel_status": "A"}))
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": t1["id"], "event_ids": [ev["id"]]}))
    assert org.ok(org.get("a1", f"/api/lines/{l1['id']}"))["status"] == "S7"


def test_scrap_return_partial_allocate_can_take_second_tl_doc(org, ref):
    """退库单数量不够核销整件报废：行保持 S6，可再挂第二张退库单（TL），核销满额才自动结案。"""
    p = org.photo("a1")
    l2 = issue(org, ref, qty=5)
    org.ok(org.post("a1", f"/api/lines/{l2['id']}/scrap",
                    {"mode": "WHOLE", "qty": 5, "reason": "F01", "photos": [p]}))
    ev_id = org.ok(org.get("keeper", "/api/returns/pending?kind=SCRAP"))[0]["event_id"]
    tl1 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 3, "src_bill_no": l2["_doc"]["no"]}])
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": tl1["id"], "event_ids": [ev_id]}))
    assert org.ok(org.get("a1", f"/api/lines/{l2['id']}"))["status"] == "S6"
    tl2 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2, "src_bill_no": l2["_doc"]["no"]}])
    res = org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": tl2["id"], "event_ids": [ev_id]}))
    assert not res["leftover"]
    assert org.ok(org.get("a1", f"/api/lines/{l2['id']}"))["status"] == "S7"


def test_concurrent_consume_cannot_overdraw(org, ref):
    """同一行两笔扣料同时提交：后到的一方要等前一方提交后再按新结存校验，不能把结存扣成负数。"""
    line = issue(org, ref, qty=10)
    photo = org.photo("a1")
    uid = ref.user("a1")
    results: dict[str, str] = {}

    async def consume(tag: str, start_delay: float, hold: float) -> None:
        if start_delay:
            await asyncio.sleep(start_delay)
        async with dbmod.SessionLocal() as db:
            op = await db.get(User, uid)
            ln = await db.get(LedgerLine, line["id"])
            try:
                await lineops.consume(db, ln, op, 8, "D02", False, None, None, [photo])
                await asyncio.sleep(hold)  # 持有行锁一段时间，让另一笔请求撞上
                await db.commit()
                results[tag] = "ok"
            except BizError as e:
                await db.rollback()
                results[tag] = str(e)

    async def _run() -> None:
        await asyncio.gather(consume("first", 0.0, 1.0), consume("second", 0.3, 0.0))

    asyncio.run(_run())
    assert results["first"] == "ok"
    assert "超过当前结存" in results["second"]
    assert org.ok(org.get("a1", f"/api/lines/{line['id']}"))["balance"] == "2"


def test_locked_line_unlocks_after_reversal_fix(org, ref):
    """结存为负被巡检锁行；IT 复核通过冲销把结存修回正常后自动解锁，行可以继续操作。"""
    line = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{line['id']}/consume",
                    {"qty": 6, "dest": "D02", "photos": [org.photo("a1")]}))
    uid = ref.user("a1")

    async def _inject_overdraw() -> None:
        async with dbmod.SessionLocal() as db:  # 模拟历史并发留下的超扣事件
            db.add(Event(line_id=line["id"], code=line["code"], etype="CONSUME", qty=6, dest="D02",
                         operator_id=uid, holder_id=uid))
            await db.commit()

    asyncio.run(_inject_overdraw())
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    out = org.ok(org.get("a1", f"/api/lines/{line['id']}"))
    assert out["locked"] and out["balance"] == "-2"
    bad = [e for e in out["events"] if e["etype"] == "CONSUME"][-1]
    _reverse(org, bad["id"])
    out = org.ok(org.get("a1", f"/api/lines/{line['id']}"))
    assert not out["locked"] and out["balance"] == "4"
    assert not any(t["kind"] == "LOCKED_LINE" for t in org.ok(org.get("admin", "/api/todos")))
    org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {"qty": 1, "dest": "D02", "photos": [org.photo("a1")]}))

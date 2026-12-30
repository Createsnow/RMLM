"""第二轮代码检查（2026-11-25）发现的问题的回归测试：
报废批次含已冲销事件后无法挂单、关账后仍能复核通过冲销、
锁定行上的转交无法拒绝、手工改已关账月份单据的过账状态、报废单据覆盖率把已冲销事件算进分母。"""
import asyncio
from datetime import datetime

import pytest

from app.core import clock
from app import db as dbmod
from app.db.models import LedgerLine

from .helpers import close_all_recon_docs, erp_doc, issue, make_req


def _event(org, line_id, etype, who="a1"):
    return [e for e in org.ok(org.get(who, f"/api/lines/{line_id}"))["events"] if e["etype"] == etype]


def _reverse(org, event_id):
    rv = org.ok(org.post("keeper", "/api/reversals", {"event_id": event_id, "reason": "误登"}))
    org.ok(org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": True}))


def _scrap(org, line_id, qty):
    org.ok(org.post("a1", f"/api/lines/{line_id}/scrap",
                    {"mode": "WHOLE", "qty": qty, "reason": "F01", "box": "BOX-1", "photos": [org.photo("a1")]}))


def test_scrap_return_with_reversed_event_can_still_allocate(org, ref):
    """两笔报废退库中一笔被冲销后，其余报废退库仍可挂金蝶退库单（TL）核销，结存同步恢复。"""
    l1 = issue(org, ref, qty=10)
    _scrap(org, l1["id"], 2)
    _scrap(org, l1["id"], 3)
    evs = sorted(e["id"] for e in _event(org, l1["id"], "SCRAP"))
    _reverse(org, evs[0])
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 3, "src_bill_no": l1["_doc"]["no"]}])
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": tl["id"], "event_ids": [evs[1]]}))
    out = org.ok(org.get("a1", f"/api/lines/{l1['id']}"))
    assert out["scrap_pending"] == "0" and out["balance"] == "7"


def test_scrap_return_reversed_event_cannot_be_allocated(org, ref):
    l1 = issue(org, ref, qty=10)
    _scrap(org, l1["id"], 2)
    ev_id = _event(org, l1["id"], "SCRAP")[0]["id"]
    _reverse(org, ev_id)
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2}])
    r = org.post("keeper", "/api/returns/allocate", {"erp_doc_id": tl["id"], "event_ids": [ev_id]})
    assert r.status_code == 400


@pytest.mark.parametrize("initiator", ["keeper", "admin"])
def test_pending_reversal_cannot_take_effect_after_period_closed(org, ref, initiator):
    """关账后不能冲销该月事件：冲销在关账前发起、关账后才复核的，复核时也必须拦住，只能驳回。
    （第三轮起有待复核冲销时不能关账，正常走不到这里；这里直接写关账记录，验证复核时的兜底校验。）"""
    l1 = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/consume",
                    {"qty": 2, "dest": "D02", "photos": [org.photo("a1")]}))
    ev = _event(org, l1["id"], "CONSUME")[0]
    rv = org.ok(org.post(initiator, "/api/reversals", {"event_id": ev["id"], "reason": "误登"}))
    pending, = org.ok(org.get("admin", "/api/reversals"))
    assert pending["operator_id"] == ref.user(initiator) and pending["can_review"]
    clock.set_now(datetime(2026, 12, 2, 9, 0))
    from app.platform.queries import set_period_close

    async def _close():
        async with dbmod.SessionLocal() as db:
            await set_period_close(db, "2026-11", closed=True)
            await db.commit()

    asyncio.run(_close())
    r = org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": True})
    assert r.status_code == 400 and "已关账" in r.json()["detail"]
    assert org.ok(org.get("a1", f"/api/lines/{l1['id']}"))["balance"] == "8"
    # 驳回仍然可以，待办随之关闭
    org.ok(org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": False, "note": "已关账"}))
    assert not any(t["kind"] == "REVERSAL_REVIEW" for t in org.ok(org.get("admin", "/api/todos")))


def test_receiver_can_reject_transfer_on_locked_line(org, ref):
    """行被锁定（结存异常）时，受让人仍要能拒绝待确认的转交，否则待办一直挂着、按规则升级。"""
    l1 = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/transfer", {"to_user_id": ref.user("a2"), "reason": "换人做"}))
    req = [e for e in _event(org, l1["id"], "TRANSFER_REQ")][0]
    async def _lock():
        async with dbmod.SessionLocal() as db:
            (await db.get(LedgerLine, l1["id"])).locked = True
            await db.commit()

    asyncio.run(_lock())
    r = org.post("a2", f"/api/transfers/{req['id']}/decide?accept=true")
    assert r.status_code == 400 and "锁定" in r.json()["detail"]
    org.ok(org.post("a2", f"/api/transfers/{req['id']}/decide?accept=false"))
    assert not any(t["kind"] == "TRANSFER_CONFIRM" for t in org.ok(org.get("a2", "/api/todos")))


def test_cannot_reopen_doc_on_closed_period(org, ref):
    """月末总关账后该月单据不能再撤销单据关账。"""
    l1 = issue(org, ref, qty=10)
    clock.set_now(datetime(2026, 12, 2, 9, 0))
    close_all_recon_docs(org, period="2026-11")
    org.ok(org.post("fin", "/api/recon/close/2026-11"))
    rec = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == l1["_doc"]["no"])
    r = org.post("fin", f"/api/recon/docs/{rec['id']}/reopen")
    assert r.status_code == 400 and "关账" in r.json()["detail"]


def test_scrap_doc_rate_ignores_reversed_events(org, ref):
    """报废退库单据覆盖率 = 整件报废已摊满退库单（TL）的占比；被冲销的报废不再计入分母。"""
    l1 = issue(org, ref, qty=10)
    _scrap(org, l1["id"], 2)
    _scrap(org, l1["id"], 3)
    evs = sorted(e["id"] for e in _event(org, l1["id"], "SCRAP"))
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2, "src_bill_no": l1["_doc"]["no"]}])
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": tl["id"], "event_ids": [evs[0]]}))
    _reverse(org, evs[1])
    obs = org.ok(org.get("vp", "/api/reports/dashboard"))["observe"]
    assert obs["scrap_doc_rate"] == 100.0

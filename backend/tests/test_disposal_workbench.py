"""统一退库核销工作台测试：良品退库 + 报废退库统一匹配单退库单（其他入库单 TL）、批量实物收货确认、工作台态势汇总。"""
from datetime import datetime

from app.core import clock

from .helpers import erp_doc, issue


def _reverse(org, event_id):
    rv = org.ok(org.post("keeper", "/api/reversals", {"event_id": event_id, "reason": "误登"}))
    org.ok(org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": True}))


def test_unified_return_and_scrap_allocation_against_single_tl(org, ref):
    """良品退库与整件报废统一进入待退库核销池，可合在同一张金蝶退库单（TL）中多对多核销，冲销自动释放。"""
    p = org.photo("a1")
    ln = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/return", {"qty": 4}))
    # 整件报废不再强求箱号，且与良品退库同进 /api/returns/pending
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 4, "reason": "F01", "photos": [p],
    }))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 2, "reason": "F02", "box": "BOX-1", "photos": [p],
    }))

    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    assert len(pending) == 3
    kinds = {it["return_kind"] for it in pending}
    assert kinds == {"GOOD", "SCRAP"}
    # 按 kind 过滤
    assert len(org.ok(org.get("keeper", "/api/returns/pending?kind=GOOD"))) == 1
    assert len(org.ok(org.get("keeper", "/api/returns/pending?kind=SCRAP"))) == 2

    # 冲销其中 qty=2 的报废退库
    rev_target = next(it for it in pending if it["qty"] == "2")
    _reverse(org, rev_target["event_id"])
    pending2 = org.ok(org.get("keeper", "/api/returns/pending"))
    assert len(pending2) == 2

    # 一张金蝶退库单（TL，qty=8）一次核销良品退库 4 + 报废退库 4
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 8, "src_bill_no": ln["_doc"]["no"]}])
    res = org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": tl["id"],
        "event_ids": [it["event_id"] for it in pending2],
    }))
    assert not res["leftover"]
    assert org.ok(org.get("keeper", "/api/returns/pending")) == []
    # 剩余未处置 2 米（因冲销退回结存）
    ln_after = org.ok(org.get("a1", f"/api/lines/{ln['id']}"))
    assert ln_after["balance"] == "2" and ln_after["return_pending"] == "0" and ln_after["scrap_pending"] == "0"


def test_receive_batch_atomic_validation_and_permissions(org, ref):
    """批量确认退库单实物收货：校验权限、单据类型（仅 TL）与金蝶审核态，且整批原子回滚。"""
    tl_ok = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2}], erp_doc_status="C")
    tl_ok2 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="C")
    tl_draft = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="A")
    ll_doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="C")

    assert org.post("a1", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"]]}).status_code == 403

    r = org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], tl_draft["id"]]})
    assert r.status_code == 400 and "审核" in r.json()["detail"]
    docs = {d["id"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_type=TL"))}
    assert docs[tl_ok["id"]]["received"] is False

    r2 = org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], ll_doc["id"]]})
    assert r2.status_code == 400

    res = org.ok(org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], tl_ok2["id"]]}))
    assert res["count"] == 2 and all(d["received"] is True for d in res["docs"])


def test_disposal_summary_consistent_managed_vs_history_and_overdue(org, ref):
    """工作台态势汇总统一统计良品退库 + 报废退库、在管与历史源单退库单及超期预警。"""
    p = org.photo("a1")
    ln = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/return", {"qty": 3}))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 2, "reason": "F01", "photos": [p],
    }))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 1, "reason": "F02", "photos": [p],
    }))

    erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 5, "src_bill_no": ln["_doc"]["no"]}])
    erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-HIST-9999"}])

    clock.set_now(datetime(2026, 11, 15, 9, 0))
    sm = org.ok(org.get("keeper", "/api/disposal/summary"))
    assert sm["return_pending_events"] == 3
    assert sm["return_good_events"] == 1
    assert sm["return_scrap_events"] == 2
    assert sm["return_overdue_events"] == 3
    assert sm["return_unalloc_docs"] == 1
    assert sm["return_pending_receive"] == 1
    assert sm["return_pending_receive_history"] == 1
    assert sm["pending_receive_managed"] == 1
    assert sm["pending_receive_history"] == 1
    assert sm["overdue_total"] == 3

"""退废核销工作台后端接口测试：待入批过滤、多单报废批次明细与冲销态、批量实物收货确认、工作台态势汇总。"""
from datetime import datetime

from app.core import clock

from .helpers import erp_doc, issue


def _reverse(org, event_id):
    rv = org.ok(org.post("keeper", "/api/reversals", {"event_id": event_id, "reason": "误登"}))
    org.ok(org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": True}))


def test_scrap_pending_unbatched_only_excludes_batched_events(org, ref):
    """建批后的整件报废不再出现在 unbatched_only=true 列表，避免与待建批步骤重复。"""
    p = org.photo("a1")
    ln = issue(org, ref, qty=5)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 3, "reason": "F01", "box": "BOX-1", "photos": [p],
    }))

    before_unbatched = org.ok(org.get("keeper", "/api/scrap/pending?unbatched_only=true"))
    assert len(before_unbatched) == 1
    assert before_unbatched[0]["batch_id"] is None and before_unbatched[0]["batch_no"] is None
    assert before_unbatched[0]["project_code"]

    built = org.ok(org.post("keeper", "/api/scrap/batches/build"))["created"]
    assert len(built) == 1

    # 建批后待入批列表立刻清空
    after_unbatched = org.ok(org.get("keeper", "/api/scrap/pending?unbatched_only=true"))
    assert after_unbatched == []

    # 兼容调用（不带参数）仍返回未核销整件报废，但带出所属批次信息
    all_pending = org.ok(org.get("keeper", "/api/scrap/pending"))
    assert len(all_pending) == 1
    assert all_pending[0]["batch_no"] == built[0]
    assert all_pending[0]["batch_id"] is not None


def test_scrap_batch_enrichment_multi_doc_and_reversed(org, ref):
    """报废批次含部分冲销及多张报废单分批核销时，完整返回逐项余量、冲销标记与全部关联报废单收货状态。"""
    p = org.photo("a1")
    ln = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 5, "reason": "F01", "box": "BOX-1", "photos": [p],
    }))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 2, "reason": "F02", "box": "BOX-1", "photos": [p],
    }))
    org.ok(org.post("keeper", "/api/scrap/batches/build"))
    b0 = org.ok(org.get("keeper", "/api/scrap/batches"))[0]
    assert b0["active_item_count"] == 2 and b0["reversed_item_count"] == 0
    assert b0["total_qty"] == "7" and b0["rest_qty"] == "7"

    # 冲销其中 qty=2 的整件报废
    rev_target = [it for it in b0["items"] if it["qty"] == "2"][0]
    _reverse(org, rev_target["event_id"])

    # 先挂第一张 BF（数量 3），部分核销
    bf1 = erp_doc(org, "BF", [{"material_code": "M-CABLE", "qty": 3}])
    org.ok(org.post("keeper", f"/api/scrap/batches/{b0['id']}/bind?erp_doc_id={bf1['id']}"))
    b1 = org.ok(org.get("keeper", "/api/scrap/batches"))[0]
    assert b1["status"] == "OPEN"
    assert b1["active_item_count"] == 1 and b1["reversed_item_count"] == 1
    assert b1["total_qty"] == "5" and b1["allocated_qty"] == "3" and b1["rest_qty"] == "2"
    rev_item = [it for it in b1["items"] if it["event_id"] == rev_target["event_id"]][0]
    live_item = [it for it in b1["items"] if it["event_id"] != rev_target["event_id"]][0]
    assert rev_item["reversed"] is True and rev_item["rest"] == "0"
    assert live_item["reversed"] is False and live_item["allocated_qty"] == "3" and live_item["rest"] == "2"
    assert live_item["line_id"] == ln["id"] and live_item["unit"]

    # 再挂第二张 BF（数量 2），核销完结
    bf2 = erp_doc(org, "BF", [{"material_code": "M-CABLE", "qty": 2}])
    org.ok(org.post("keeper", f"/api/scrap/batches/{b0['id']}/bind?erp_doc_id={bf2['id']}"))
    b2 = org.ok(org.get("keeper", "/api/scrap/batches"))[0]
    assert b2["status"] == "BOUND" and b2["rest_qty"] == "0"
    assert {d["no"] for d in b2["erp_docs"]} == {bf1["no"], bf2["no"]}
    assert b2["unreceived_doc_count"] == 2 and b2["all_received"] is False

    # 批量确认两张关联报废单实物收货
    rec = org.ok(org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [bf1["id"], bf2["id"]]}))
    assert rec["count"] == 2
    b3 = org.ok(org.get("keeper", "/api/scrap/batches"))[0]
    assert b3["all_received"] is True and b3["unreceived_doc_count"] == 0


def test_receive_batch_atomic_validation_and_permissions(org, ref):
    """批量确认实物收货：校验权限、单据类型与金蝶审核态，且整批原子回滚。"""
    tl_ok = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2}], erp_doc_status="C")
    tl_draft = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="A")
    ll_doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="C")

    # 普通申请人无权批量确认实物
    assert org.post("a1", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"]]}).status_code == 403

    # 含未审核单据时整批失败并原子回滚，已审核单据不被部分标记
    r = org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], tl_draft["id"]]})
    assert r.status_code == 400 and "审核" in r.json()["detail"]
    docs = {d["id"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_type=TL"))}
    assert docs[tl_ok["id"]]["received"] is False

    # 含非退废单据（LL）拒绝
    r2 = org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], ll_doc["id"]]})
    assert r2.status_code == 400

    # 全部合规时批量确认成功
    bf_ok = erp_doc(org, "BF", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="C")
    res = org.ok(org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], bf_ok["id"]]}))
    assert res["count"] == 2 and all(d["received"] is True for d in res["docs"])


def test_disposal_summary_consistent_managed_vs_history_and_overdue(org, ref):
    """工作台态势汇总严格区分在管与历史源单、待入批与待核销批次以及超期预警。"""
    p = org.photo("a1")
    ln = issue(org, ref, qty=10)
    # 登记一笔退库（随后将时间推进 8 天触发超期预警）
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/return", {"qty": 3}))
    # 登记一笔整件报废并建批，再登记一笔留在待入批
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 2, "reason": "F01", "box": "BOX-1", "photos": [p],
    }))
    org.ok(org.post("keeper", "/api/scrap/batches/build"))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 1, "reason": "F01", "box": "BOX-1", "photos": [p],
    }))

    # 一张在管退料单 + 一张历史源单退料单 + 一张在管报废单
    erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 3, "src_bill_no": ln["_doc"]["no"]}])
    erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-HIST-9999"}])
    erp_doc(org, "BF", [{"material_code": "M-CABLE", "qty": 2, "src_bill_no": ln["_doc"]["no"]}])

    clock.set_now(datetime(2026, 11, 15, 9, 0))
    sm = org.ok(org.get("keeper", "/api/disposal/summary"))
    assert sm["return_pending_events"] == 1
    assert sm["return_overdue_events"] == 1
    assert sm["return_unalloc_docs"] == 1
    assert sm["return_pending_receive"] == 1
    assert sm["return_pending_receive_history"] == 1
    assert sm["scrap_unbatched_events"] == 1
    assert sm["scrap_unbatched_boxes"] == 1
    assert sm["scrap_open_batches"] == 1
    assert sm["scrap_unalloc_docs"] == 1
    assert sm["scrap_pending_receive"] == 1
    assert sm["pending_receive_managed"] == 2
    assert sm["pending_receive_history"] == 1
    assert sm["overdue_total"] == 3  # 1 return + 2 scrap events all > 7 days

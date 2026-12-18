"""首页分别使用台账行、退库记录和待收货单据的原有统计范围。"""
from .helpers import erp_doc, issue


def test_dashboard_lines_and_pending_events_have_different_units(org, ref):
    line = issue(org, ref, qty=10)
    issue(org, ref, who="a2", sign=False)
    url = f"/api/lines/{line['id']}"
    org.ok(org.post("a1", url + "/return", {"qty": 3}))
    counts = org.ok(org.get("keeper", "/api/reports/dashboard"))["counts"]
    assert (counts["active"], counts["to_sign"], counts["doc_pending"]) == (1, 1, 0)
    assert org.ok(org.get("keeper", "/api/disposal/summary"))["return_pending_events"] == 1

    org.ok(org.post("a1", url + "/scrap", {
        "mode": "WHOLE", "qty": 7, "reason": "F01", "photos": [org.photo("a1")],
    }))
    counts = org.ok(org.get("keeper", "/api/reports/dashboard"))["counts"]
    assert (counts["active"], counts["doc_pending"], counts["scrap_pending"]) == (0, 1, 1)
    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    assert [e["return_kind"] for e in pending] == ["GOOD", "SCRAP"]

    # 同一退库事件分摊至多张单据后，按事件汇总余量，保持未摊满记录的顺序。
    cable = {"material_code": "M-CABLE", "src_bill_no": line["_doc"]["no"]}
    for qty, remaining in ((0.5, 2.5), (1.5, 1)):
        tl = erp_doc(org, "TL", [{**cable, "qty": qty}])
        receipt = org.ok(org.post("keeper", "/api/returns/allocate", {
            "erp_doc_id": tl["id"], "event_ids": [pending[0]["event_id"]],
        }))
        result, = receipt["event_results"]
        assert result["event_id"] == pending[0]["event_id"]
        assert float(result["allocated"]) == qty and float(result["remaining"]) == remaining
    rows = org.ok(org.get("keeper", "/api/returns/pending"))
    assert [(r["return_kind"], r["rest"]) for r in rows] == [("GOOD", "1"), ("SCRAP", "7")]
    sm = org.ok(org.get("keeper", "/api/disposal/summary"))
    assert sm["return_pending_events"] == len(rows) == 2
    assert sm["return_pending_receive"] == 2

    last = erp_doc(org, "TL", [{**cable, "qty": 8}])
    org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": last["id"], "event_ids": [r["event_id"] for r in rows],
    }))
    sm = org.ok(org.get("keeper", "/api/disposal/summary"))
    assert sm["return_pending_events"] == 0
    assert sm["return_pending_receive"] == 3
    assert org.ok(org.get("keeper", "/api/reports/dashboard"))["counts"]["doc_pending"] == 0


def test_dashboard_receipts_only_count_valid_unreceived_non_history_docs(org, ref):
    line = issue(org, ref)
    cable = {"material_code": "M-CABLE", "qty": 1, "src_bill_no": line["_doc"]["no"]}
    erp_doc(org, "TL", [cable], erp_doc_status="A")
    erp_doc(org, "TL", [cable], erp_cancel_status="B")
    erp_doc(org, "TL", [{**cable, "src_bill_no": "QTCK-HIST-9999"}])
    doc = erp_doc(org, "TL", [cable, cable])
    summary = "/api/disposal/summary"
    sm = org.ok(org.get("keeper", summary))
    assert sm["return_pending_receive"] == 1
    assert sm["return_pending_receive_history"] == 1
    org.ok(org.post("keeper", f"/api/erp/docs/{doc['id']}/receive"))
    assert org.ok(org.get("keeper", summary))["return_pending_receive"] == 0
    assert org.get("fin", summary).status_code == 403
    assert org.get("a1", summary).status_code == 403

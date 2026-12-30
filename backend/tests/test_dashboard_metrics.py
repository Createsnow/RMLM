"""首页分别按台账行、退库记录和关联申请的待收货单据统计。"""
from .helpers import erp_doc, issue, make_req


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


def _assert_receipt_links(org, expected):
    """这些用例中的退库单均已审核、未作废且未收货，只有与申请的关联会变化。"""
    sm = org.ok(org.get("keeper", "/api/disposal/summary"))
    assert sm["return_pending_receive"] == sm["pending_receive_managed"] == sum(expected.values())
    records = org.ok(org.get("fin", "/api/recon/docs"))
    assert {d["doc_id"] for r in records for d in r["in_docs"]} == {did for did, linked in expected.items() if linked}
    for query in ("doc_type=TL", "biz_state=RETURN_WORK&exclude_history_src=true&compact=true"):
        docs = org.ok(org.get("keeper", f"/api/erp/docs?{query}"))
        assert {d["id"]: d["linked_to_requisition"] for d in docs} == expected


def test_dashboard_receipts_follow_first_and_last_binding_on_the_whole_outbound_doc(org, ref):
    cable = {"material_code": "M-CABLE", "qty": 1}
    mpo = {"material_code": "M-MPO", "qty": 1}
    out = erp_doc(org, "AB", [cable, {**mpo, "erp_entry_id": 3012}])
    no_source = erp_doc(org, "TL", [cable])
    by_no = erp_doc(org, "TL", [{**cable, "src_bill_no": out["no"]}])
    by_entry = erp_doc(org, "TL", [{**mpo, "src_entry_id": 3012}])
    unlinked = {d["id"]: False for d in (no_source, by_no, by_entry)}
    _assert_receipt_links(org, unlinked)

    # 只绑定第一行，引用同一出库单第二行的退库单也随整单纳入。
    req = make_req(org, ref, qty=1)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    _assert_receipt_links(org, unlinked)
    line = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": out["lines"][0]["id"],
        "expected_qty": out["lines"][0]["qty"],
    }))
    _assert_receipt_links(org, {no_source["id"]: False, by_no["id"]: True, by_entry["id"]: True})

    org.ok(org.post("keeper", f"/api/erp/unbind/{line['id']}", {"reason": "错绑撤回"}))
    _assert_receipt_links(org, unlinked)


def test_receipt_without_source_needs_live_allocation_to_requisition(org, ref):
    line = issue(org, ref)
    org.ok(org.post("a1", f"/api/lines/{line['id']}/return", {"qty": 1}))
    event, = org.ok(org.get("keeper", "/api/returns/pending"))
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1}])
    _assert_receipt_links(org, {tl["id"]: False})
    org.ok(org.post("keeper", "/api/returns/allocate-manual", {
        "allocations": [{"event_id": event["event_id"], "erp_line_id": tl["lines"][0]["id"], "qty": 1}],
    }))
    _assert_receipt_links(org, {tl["id"]: True})

    reversal = org.ok(org.post("keeper", "/api/reversals", {"event_id": event["event_id"], "reason": "误登"}))
    _assert_receipt_links(org, {tl["id"]: True})
    org.ok(org.post("admin", f"/api/reversals/{reversal['id']}/decide", {"approve": True}))
    _assert_receipt_links(org, {tl["id"]: False})


def test_receipt_allocation_on_split_scrap_follows_root_requisition(org, ref):
    line = issue(org, ref)
    photo = org.photo("a1")
    split = org.ok(org.post("a1", f"/api/lines/{line['id']}/split", {"pieces": [1], "photos": [photo]}))
    child = org.ok(org.get("a1", f"/api/lines/by-code/{split['result']['children'][0]}"))
    org.ok(org.post("a1", f"/api/lines/{child['id']}/scrap", {
        "mode": "WHOLE", "qty": 1, "reason": "F01", "photos": [photo],
    }))
    event, = org.ok(org.get("keeper", "/api/returns/pending"))
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "OLD-OUT"}])
    org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": tl["id"], "event_ids": [event["event_id"]],
    }))
    _assert_receipt_links(org, {tl["id"]: True})


def test_dashboard_receipts_only_count_valid_unreceived_linked_docs(org, ref):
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

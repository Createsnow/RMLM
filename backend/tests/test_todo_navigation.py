from app.db.models import Todo
from app.platform.wecom.push import link_of
from tests.helpers import erp_doc, make_req


def test_card_targets_business_object():
    for kind, ref_type, ref_id, path in [
        ("RETURN_DOC", "event", 72, "/returns?view=pending&event=72"),
        ("LINE_APPROVE", "event", 73, "/m/approve?event=73"),
        ("ERP_UNBOUND", "erpline", 74, "/issue?view=unbound&line=74"),
        ("APPROVE", "req", 75, "/m/req/75"),
        ("TRANSFER_CONFIRM", "event", 76, "/m/todos?transfer=76"),
        ("CLOSE_REMIND", "period", 202602, "/recon?tab=close&period=2026-02"),
    ]:
        assert link_of(Todo(id=999, kind=kind, ref_type=ref_type, ref_id=ref_id)).endswith(path)


def test_only_target_unbound_line_qualifies(org, ref):
    a = org
    req = make_req(a, ref, qty=5)
    a.ok(a.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    a.ok(a.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    item = {"material_code": "M-CABLE", "qty": 5}
    doc = erp_doc(a, "LL", [item, item])
    other = erp_doc(a, "LL", [item])
    first, target = [line["id"] for line in doc["lines"]]
    url = "/api/erp/docs?page=1&page_size=10"

    def matches(query):
        return [d["id"] for d in a.ok(a.get("keeper", url + query))["items"]]

    assert matches(f"&doc_id={other['id']}") == [other["id"]]
    assert matches(f"&line_id={target}&unbound_only=true") == [doc["id"]]
    assert matches(f"&doc_id={other['id']}&line_id={target}") == []
    assert a.get("a1", url + f"&doc_id={doc['id']}").status_code == 403
    a.ok(a.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": target, "expected_qty": doc["lines"][1]["qty"],
    }))
    assert matches(f"&line_id={target}&unbound_only=true") == []
    assert matches(f"&line_id={first}&unbound_only=true") == [doc["id"]]
    assert matches(f"&line_id={target}") == [doc["id"]]

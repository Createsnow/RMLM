"""电脑领用台账批量去向登记。用真实申请、领料和签收生成可核对的行快照。"""
from datetime import timedelta

import pytest

from app.core import clock

from .helpers import erp_doc, issue


@pytest.fixture
def pair(org, ref):
    return [issue(org, ref), issue(org, ref, material="M-MPO", qty=4)]


def _item(line, qty=None, photo=None):
    branch = "normal"
    if line["status"] != "S5" and line["lab_pending_count"]:
        branch = "lab"
    elif line["out_dest"]:
        branch = "out"
    item = {"line_id": line["id"], "holder_id": line["holder_id"], "balance": line["balance"],
            "status": line["status"], "status_branch": branch}
    if qty is not None:
        item["qty"] = qty
    if photo is not None:
        item["photos"] = [photo]
    return item


def _post(org, action, items, who="a1", **fields):
    return org.post(who, "/api/lines/batch-destination", {"action": action, "items": items, **fields})


def _read(org, lines):
    return [org.ok(org.get("a1", f"/api/lines/{line['id']}")) for line in lines]


def _todos(org, who, kind):
    return [t for t in org.ok(org.get(who, "/api/todos")) if t["kind"] == kind]


def test_good_return_individual_balances_and_proxy(org, ref):
    own = issue(org, ref)
    other = issue(org, ref, who="a2", material="M-MPO", qty=4)
    # 逆序、不同物料和计量单位，部分退与全退可同批办理，照片选填。
    items = [_item(other, 4), _item(own, 1.125)]
    assert org.ok(_post(org, "return", items, note="完好余料"))["processed"] == 2
    first, second = _read(org, [own, other])
    assert (first["balance"], first["return_pending"], first["status"]) == ("8.875", "1.125", "S2")
    assert (second["balance"], second["return_pending"], second["status"]) == ("0", "4", "S6")
    for line, proxy in [(first, False), (second, True)]:
        event, = [e for e in line["events"] if e["etype"] == "RETURN"]
        assert event["is_proxy"] is proxy and event["dest"] == "D06" and event["note"] == "完好余料"
    assert any("代您登记" in t["title"] and other["code"] in t["title"] for t in org.ok(org.get("a2", "/api/todos")))
    pending = org.ok(org.get("keeper", "/api/returns/pending?return_kind=GOOD"))
    assert {r["line_id"] for r in pending} == {own["id"], other["id"]}
    assert len(_todos(org, "keeper", "RETURN_DOC")) == 2


def test_scrap_only_whole_with_per_line_proof(org, pair):
    items = [_item(line, 2, org.photo("a1")) for line in pair]
    for photos in ([], [org.photo("a2")]):
        invalid = [items[0], {**items[1], "photos": photos}]
        r = _post(org, "scrap", invalid, reason="F01")
        assert r.status_code == 400 and "第 2 行" in r.json()["detail"]
    assert _post(org, "scrap", items).status_code == 400
    assert _post(org, "scrap", items, mode="RESIDUE", reason="F01").status_code == 422
    assert not _todos(org, "keeper", "RETURN_DOC")
    assert org.ok(_post(org, "scrap", items, reason="F01", box="BOX-1"))["processed"] == 2
    for line, item, balance in zip(_read(org, pair), items, ("8", "2")):
        assert (line["balance"], line["loss"], line["scrap_pending"]) == (balance, "0", "2")
        event, = [e for e in line["events"] if e["etype"] == "SCRAP"]
        assert (event["dest"], event["scrap_mode"], event["scrap_reason"]) == ("D05", "WHOLE", "F01")
        assert event["photos"] == item["photos"] and event["box"] == "BOX-1"
    assert len(org.ok(org.get("keeper", "/api/returns/pending?return_kind=SCRAP"))) == 2


def test_reject_invalid_selection_permissions_and_stale_snapshot(org, ref, pair):
    a, b = [_item(line, 1) for line in pair]
    assert _post(org, "return", [a]).status_code == 400
    assert _post(org, "return", [a, a]).status_code == 400
    assert _post(org, "delete", [a, b]).status_code == 422
    assert _post(org, "return", [a, b], who="b1").status_code == 403
    # 隔级上级可见，但没有代录权限。
    assert org.ok(org.get("head", f"/api/lines/{a['line_id']}"))["actions"]["return"] is False
    assert _post(org, "return", [a, b], who="head").status_code == 403
    for changed in ({"status": "S2"}, {"holder_id": ref.user("a2")}, {"balance": "3"}, {"status_branch": "lab"}):
        assert _post(org, "return", [a, {**b, **changed}]).status_code == 400
    for qty in (None, 0, -1, 0.1234, 5):
        r = _post(org, "return", [a, {**b, "qty": qty}])
        assert r.status_code == 400 and "第 2 行" in r.json()["detail"]
    assert all(line["status"] == "S1" for line in _read(org, pair))
    assert not _todos(org, "keeper", "RETURN_DOC")


def test_consume_loss_and_lab_branch(org, pair):
    items = [_item(line, 1, org.photo("a1")) for line in pair]
    assert _post(org, "consume", items, dest="D01").status_code == 400  # 缺出货单号
    assert _post(org, "consume", items, dest="D06").status_code == 400  # 退库不能走耗用
    assert _post(org, "consume", items, is_loss=True, loss_reason="L5").status_code == 400
    org.ok(_post(org, "consume", items, dest="D02"))
    experiment = _read(org, pair)
    assert all(line["lab_pending_count"] == 1 and line["consumed"] == "1" for line in experiment)
    # 同为 S2，其中一行回填了实验结论，旧快照失效，刷新后也不能混选。
    eid = experiment[0]["lab_pending"][0]
    org.ok(org.post("a1", f"/api/events/{eid}/conclusion", {"text": "合格", "photos": []}))
    current = _read(org, pair)
    for lines in (experiment, current):
        assert _post(org, "return", [_item(line, 1) for line in lines]).status_code == 400
    org.ok(org.post("a1", f"/api/events/{experiment[1]['lab_pending'][0]}/conclusion", {"text": "合格"}))
    loss = [_item(line, 0.5, org.photo("a1")) for line in _read(org, pair)]
    org.ok(_post(org, "consume", loss, is_loss=True, loss_reason="L1"))
    assert all(line["loss"] == "0.5" for line in _read(org, pair))
    assert _post(org, "consume", loss, is_loss=True, loss_reason="L1").status_code == 400


def test_hold_out_move_and_mixed_status(org, ref, pair):
    stock = ref.location("LOC-A3")
    org.ok(org.post("a1", f"/api/lines/{pair[0]['id']}/hold", {"location_id": stock, "photos": [org.photo("a1")]}))
    assert _post(org, "return", [_item(line, 1) for line in _read(org, pair)]).status_code == 400  # S3 / S1
    org.ok(org.post("a1", f"/api/lines/{pair[1]['id']}/hold",
                    {"dest": "D08", "location_text": "委外厂", "photos": [org.photo("a1")]}))
    mixed = _read(org, pair)
    assert all(line["status"] == "S3" for line in mixed)
    assert _post(org, "move", [_item(line) for line in mixed], location_id=stock).status_code == 400
    org.ok(org.post("a1", f"/api/lines/{pair[1]['id']}/move", {"location_id": stock}))
    items = [_item(line, photo=org.photo("a1")) for line in _read(org, pair)]
    org.ok(_post(org, "out", items, dest="D09", location_text="展会现场"))
    away = _read(org, pair)
    assert all(line["out_dest"] == "D09" and line["location_text"] == "展会现场" for line in away)
    org.ok(_post(org, "move", [_item(line) for line in away], location_id=stock))
    for line, initial in zip(_read(org, pair), pair):
        assert line["location_id"] == stock and not line["out_dest"] and line["balance"] == initial["balance"]


def test_overdue_and_stale_status(org, ref, pair):
    items = [_item(line, photo=org.photo("a1")) for line in pair]
    org.ok(_post(org, "hold", items, location_id=ref.location("LOC-A3")))
    held = _read(org, pair)
    assert all(line["status"] == "S3" for line in held)
    clock.advance(timedelta(days=31))
    assert _post(org, "return", [_item(line, 1) for line in held]).status_code == 400
    overdue = _read(org, pair)
    assert all(line["status"] == "S5" for line in overdue)
    items = [_item(line, photo=org.photo("a1")) for line in overdue]
    assert _post(org, "hold", items, location_id=ref.location("LOC-A3")).status_code == 400
    assert _post(org, "out", items, dest="D08", location_text="委外厂").status_code == 400
    org.ok(_post(org, "return", [_item(line, 1) for line in overdue]))


def test_unsigned_pending_and_closed_are_not_active_even_when_same_status(org, ref):
    lines = [issue(org, ref, sign=False) for _ in range(2)]

    def blocked(status):
        current = _read(org, lines)
        assert all(line["status"] == status for line in current)
        r = _post(org, "transfer", [_item(line) for line in current], to_user_id=ref.user("a2"), reason="装配")
        assert r.status_code == 400
        assert not _todos(org, "a2", "TRANSFER_CONFIRM")

    blocked("S0")
    for line in lines:
        org.ok(org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("a1")]}))
    org.ok(_post(org, "return", [_item(line, 10) for line in _read(org, lines)]))
    blocked("S6")
    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    doc = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 20}])
    org.ok(org.post("keeper", "/api/returns/allocate",
                    {"erp_doc_id": doc["id"], "event_ids": [r["event_id"] for r in pending]}))
    blocked("S7")


def test_transfer_atomic_failure_and_pending_blocks_deduction(org, ref):
    lines = [issue(org, ref), issue(org, ref, who="a2")]
    items = [_item(line) for line in lines]
    # 第二行不能转给自身，第一行事件及受让人的待办都必须回滚。
    r = _post(org, "transfer", items, to_user_id=ref.user("a2"), reason="装配")
    assert r.status_code == 400 and "第 2 行" in r.json()["detail"]
    assert all(not line["pending_transfer"] for line in _read(org, lines))
    assert not _todos(org, "a2", "TRANSFER_CONFIRM")
    target = ref.user("b1")
    org.ok(_post(org, "transfer", items, to_user_id=target, reason="装配"))
    assert len(_todos(org, "b1", "TRANSFER_CONFIRM")) == 2
    for updated, before in zip(_read(org, lines), lines):
        assert updated["pending_transfer"]["to_user_id"] == target
        assert updated["holder_id"] == before["holder_id"] and updated["balance"] == before["balance"]
    assert _post(org, "return", [_item(line, 10) for line in lines]).status_code == 400

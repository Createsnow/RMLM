"""一人兼岗时，逐环节检查当前权限并保留每一步的办理记录。"""
from datetime import datetime

import pytest

from app.core import clock
from app.core.config import settings

from .helpers import issue, make_req


def _grant(org, uid, *roles):
    org.ok(org.post("admin", "/api/users/batch-roles", {"ids": [uid], "roles": ["USER", *roles]}))


@pytest.mark.parametrize("who", ["a1", "admin"])
def test_self_review_issue_confirm_and_close(org, ref, monkeypatch, who):
    """兼岗人员和管理员均可手动完成本人单据，月结仍受账期限制。"""
    monkeypatch.setattr(settings, "strict_sod", True)
    uid = ref.user(who)
    if who == "a1":
        _grant(org, uid, "APPROVER", "KEEPER", "FINANCE")

    line = issue(org, ref, who=who, approver=who, keeper=who)
    req = org.ok(org.get(who, f"/api/requisitions/{line['_req']['id']}"))
    assert req["decided_as"] == "SELF_REVIEW"
    assert req["decided_by"] == req["user"]
    assert req["user_id"] == req["issue_claimed_by_id"] == uid
    assert "自领自开" in line["flags"]
    org.ok(org.post(who, f"/api/lines/{line['id']}/consume", {
        "qty": 10, "dest": "D01", "ship_no": "SELF-OUT", "photos": [org.photo(who)],
    }))

    doc, = org.ok(org.get(who, "/api/recon/docs"))
    assert doc["erp_doc_no"] == line["_doc"]["no"]
    assert doc["can_confirm"] and uid in doc["handler_ids"]
    url = f"/api/recon/docs/{doc['id']}"
    assert org.post("keeper", f"{url}/confirm").status_code == 403
    assert org.ok(org.post(who, f"{url}/confirm"))["state"] == "CONFIRMED"
    confirmed, = org.ok(org.get(who, "/api/recon/docs"))
    assert confirmed["confirmed_by_id"] == uid and confirmed["can_close"]
    assert org.ok(org.post(who, f"{url}/close"))["state"] == "CLOSED"
    closed, = org.ok(org.get(who, "/api/recon/docs"))
    assert closed["closed_by_id"] == closed["confirmed_by_id"] == uid

    assert org.post(who, "/api/recon/close/2026-11").status_code == 400
    clock.set_now(datetime(2026, 12, 1, 9))
    assert org.ok(org.post(who, "/api/recon/close/2026-11"))["closed"]
    assert org.post(who, f"{url}/reopen").status_code == 400


def test_self_review_does_not_grant_issue_or_finance_permissions(org, ref):
    """能自审不代表能开单，拥有单据也不能绕过经手人或关账权限。"""
    uid = ref.user("a1")
    _grant(org, uid, "APPROVER", "FINANCE")
    req = make_req(org, ref)
    url = f"/api/requisitions/{req['id']}"
    approved = org.ok(org.post("a1", f"{url}/decide", {"approve": True}))
    assert not approved["can_claim_issue"]
    assert org.post("a1", f"{url}/issue-claim").status_code == 403

    line = issue(org, ref, who="a1", approver="a1", keeper="keeper")
    doc, = org.ok(org.get("a1", "/api/recon/docs"))
    assert doc["erp_doc_no"] == line["_doc"]["no"]
    url = f"/api/recon/docs/{doc['id']}"
    assert org.post("a1", f"{url}/confirm").status_code == 403
    _grant(org, uid, "APPROVER", "KEEPER", "FINANCE")
    assert org.post("a1", f"{url}/confirm").status_code == 403
    org.ok(org.post("keeper", f"{url}/confirm"))
    _grant(org, uid, "APPROVER", "KEEPER")
    assert org.post("a1", f"{url}/close").status_code == 403

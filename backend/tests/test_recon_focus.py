"""待办定位沿用对账可见范围，首页异常数与筛选结果一致。"""
from .helpers import issue
from .recon_helpers import make_pool_doc, partial_issue


def test_recon_record_focus_respects_scope_and_pagination(org, ref):
    make_pool_doc(org, ref)
    issue(org, ref, qty=3, sign=False)
    issue(org, ref, qty=2, sign=False)
    mine = org.ok(org.get("keeper", "/api/recon/docs"))
    assert len(mine) == 2
    url = "/api/recon/docs?page=1&page_size=1&include_summary=true&record_id="
    target = org.ok(org.get("keeper", url + str(mine[1]["id"])))
    assert target["total"] == 1 and target["items"][0]["id"] == mine[1]["id"]
    assert target["summary"]["scope"] == "mine"
    assert org.ok(org.get("keeper", url + "0"))["items"] == []

    pool, = org.ok(org.get("keeper", "/api/recon/docs?scope=unclaimed"))
    link = url + str(pool["id"])
    public = org.ok(org.get("keeper", link))
    assert public["summary"]["scope"] == "unclaimed"
    assert public["items"][0]["can_claim"]
    assert org.ok(org.get("keeper", link + "&scope=mine"))["total"] == 0
    org.ok(org.post("admin", f"/api/recon/docs/{pool['id']}/claim"))
    assert org.ok(org.get("keeper", link))["items"] == []
    assert org.ok(org.get("keeper", link + "&scope=all"))["items"] == []
    assert org.ok(org.get("fin", link))["items"][0]["id"] == pool["id"]


def test_unclosed_issues_match_summary_and_preserve_historical_filter(org, ref):
    for who in ("keeper", "keeper", "admin"):
        partial_issue(org, ref, keeper=who)
    first, second = org.ok(org.get("keeper", "/api/recon/docs?only_issues=true"))
    org.ok(org.post("fin", f"/api/recon/docs/{first['id']}/close"))
    url = "/api/recon/docs?page=1&page_size=1&only_issues=true&include_summary=true"
    assert org.ok(org.get("keeper", url))["total"] == 2
    mine = org.ok(org.get("keeper", url + "&unclosed=true&scope=mine"))
    assert mine["total"] == mine["summary"]["unclosed_issue_docs"] == 1
    assert mine["items"][0]["id"] == second["id"]
    all_docs = org.ok(org.get("fin", url + "&unclosed=true&scope=all"))
    assert all_docs["total"] == all_docs["summary"]["unclosed_issue_docs"] == 2
    assert all_docs["summary"]["issue_docs"] == 3

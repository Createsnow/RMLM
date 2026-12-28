"""全局交互与衔接优化后端接口测试：对账待复核冲销门禁、转交详情、团队在制超期统计、已审历史与报表穿透 ID。"""
from datetime import datetime

from app.core import clock

from .helpers import issue, make_req


def test_recon_summary_and_periods_include_pending_reversals(org, ref):
    """对账汇总与月末关账列表准确统计待复核冲销，复核后清零。"""
    ln = issue(org, ref, qty=5)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/return", {"qty": 2}))
    ev = [e for e in org.ok(org.get("a1", f"/api/lines/{ln['id']}"))["events"] if e["etype"] == "RETURN"][0]

    rv = org.ok(org.post("keeper", "/api/reversals", {"event_id": ev["id"], "reason": "误登"}))
    sm = org.ok(org.get("fin", "/api/recon/summary"))
    assert sm["pending_reversals"] == 1
    periods = {p["period"]: p for p in org.ok(org.get("fin", "/api/recon/periods"))}
    assert periods["2026-11"]["pending_reversals"] == 1

    org.ok(org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": True}))
    sm2 = org.ok(org.get("fin", "/api/recon/summary"))
    assert sm2["pending_reversals"] == 0
    periods2 = {p["period"]: p for p in org.ok(org.get("fin", "/api/recon/periods"))}
    assert periods2["2026-11"]["pending_reversals"] == 0


def test_transfer_detail_endpoint_and_permissions(org, ref):
    """转交确认接口返回完整物料/数量/转出人/原因，无关人员无权读取。"""
    ln = issue(org, ref, qty=4)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/transfer", {"to_user_id": ref.user("a2"), "reason": "移交测试"}))
    ev = [e for e in org.ok(org.get("a1", f"/api/lines/{ln['id']}"))["events"] if e["etype"] == "TRANSFER_REQ"][0]

    detail = org.ok(org.get("a2", f"/api/transfers/{ev['id']}"))
    assert detail["line_id"] == ln["id"]
    assert detail["code"] == ln["code"]
    assert detail["material_code"] == "M-CABLE"
    assert detail["balance"] == "4"
    assert detail["reason"] == "移交测试"
    assert detail["can_decide"] is True

    # 跨组无关人员 b1 无权查看
    assert org.get("b1", f"/api/transfers/{ev['id']}").status_code == 403


def test_team_endpoint_includes_subordinate_line_stats(org, ref):
    """我的团队接口返回每位下属的在制、超期与待签收领用行数。"""
    # 一条已签收将在 11-20 超期的行
    issue(org, ref, qty=3, expected_return="2026-11-10")
    # 一条已绑定但未签收的行
    issue(org, ref, qty=2, sign=False)

    clock.set_now(datetime(2026, 11, 20, 9, 0))
    team = org.ok(org.get("lead_a", "/api/org/team"))
    a1_row = [u for u in team["subordinates"] if u["username"] == "a1"][0]
    assert a1_row["active_lines"] == 1
    assert a1_row["overdue_lines"] == 1
    assert a1_row["unsigned_lines"] == 1


def test_requisitions_approved_by_me_scope(org, ref):
    """待我审核「我已审核」页签按当前用户审批记录返回历史单据。"""
    r1 = make_req(org, ref, qty=2)
    org.ok(org.post("lead_a", f"/api/requisitions/{r1['id']}/decide", {"approve": True}))
    r2 = make_req(org, ref, qty=1, remark="测试驳回")
    org.ok(org.post("lead_a", f"/api/requisitions/{r2['id']}/decide", {"approve": False, "note": "数量不符"}))

    mine_reviewed = org.ok(org.get("lead_a", "/api/requisitions?scope=approved_by_me"))
    nos = {r["no"] for r in mine_reviewed}
    assert r1["no"] in nos and r2["no"] in nos


def test_reports_monthly_quarterly_include_drilldown_ids(org, ref):
    """月度与季度清单返回申请 ID 与领用行 ID，支持前端直接点击穿透。"""
    r_r06 = make_req(org, ref, qty=2, reason_code="R06", remark="特殊实验验证")
    ln = issue(org, ref, qty=4)

    monthly = org.ok(org.get("fin", "/api/reports/monthly?period=2026-11"))
    r06_row = [x for x in monthly["r06"] if x["no"] == r_r06["no"]][0]
    assert r06_row["id"] == r_r06["id"] and r06_row["project"] == "PDJ001"

    quarterly = org.ok(org.get("fin", "/api/reports/quarterly"))
    sample_row = [x for x in quarterly["stocktake_sample"] if x["code"] == ln["code"]][0]
    assert sample_row["id"] == ln["id"] and sample_row["material"] == "室内光缆" and sample_row["holder"]


def test_ledger_lines_list_includes_reason_code_and_search(org, ref):
    """台账列表返回领料原因编码并支持按原因编码检索。"""
    ln = issue(org, ref, qty=3, reason_code="R03", customer_code="1195")
    rows = org.ok(org.get("a1", "/api/lines?scope=mine"))
    target = [x for x in rows if x["id"] == ln["id"]][0]
    assert target["reason_code"] == "R03"
    assert target["customer_code"] == "1195"

    matched = org.ok(org.get("a1", "/api/lines?scope=mine&q=r03"))
    assert [x["id"] for x in matched] == [ln["id"]]

from datetime import datetime, timedelta

from app.core import clock

from .helpers import close_all_recon_docs, erp_doc, issue, make_req


# ------------------------------------------------------------------ 申请与审核
def test_requisition_requires_remark_and_open_project(org, ref):
    body = {"project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": " ",
            "expected_return": "2026-12-01", "items": [{"material_id": ref.material("M-CABLE"), "qty": 1}]}
    r = org.post("a1", "/api/requisitions", body)
    assert r.status_code == 400 and "备注" in r.json()["detail"]
    body.update(remark="x", project_id=ref.project("PDJ999"))
    assert "结项" in org.post("a1", "/api/requisitions", body).json()["detail"]


def test_requisition_null_fields_and_validation_messages(org, ref):
    base = {"project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "验证明细",
            "expected_return": "2026-12-01", "items": [{"material_id": ref.material("M-CABLE"), "qty": 1}]}
    r = org.post("a1", "/api/requisitions", {**base, "project_id": None})
    assert r.status_code == 400 and "项目" in r.json()["detail"]
    r = org.post("a1", "/api/requisitions", {**base, "expected_return": None})
    assert r.status_code == 400 and "预计归还日" in r.json()["detail"]
    r = org.post("a1", "/api/requisitions", {**base, "items": [{"material_id": ref.material("M-CABLE"), "qty": None}]})
    assert r.status_code == 400 and "数量" in r.json()["detail"]
    # 全局 422 校验错误也应返回中文字符串而非原始 Pydantic JSON 数组
    r = org.post("lead_a", "/api/delegates", {"agent_id": None, "start_at": None, "end_at": None})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str) and "代理人" in r.json()["detail"]


def test_approval_routing_and_separation(org, ref):
    req = make_req(org, ref, who="a1")
    assert req["approver"] == "组长甲"
    # 本人、同组、其他组长都不能审
    assert org.post("a1", f"/api/requisitions/{req['id']}/decide", {"approve": True}).status_code == 403
    assert org.post("a2", f"/api/requisitions/{req['id']}/decide", {"approve": True}).status_code == 403
    assert org.post("lead_b", f"/api/requisitions/{req['id']}/decide", {"approve": True}).status_code == 403
    # 驳回必须写原因
    assert org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": False}).status_code == 400
    out = org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert out["status"] == "APPROVED" and out["decided_as"] == "SELF"
    # 部门负责人的申请交给研发副总
    assert make_req(org, ref, who="head")["approver"] == "副总"


def test_delegate_rules(org, ref):
    now = clock.now()
    span = {"start_at": now.isoformat(), "end_at": (now + timedelta(days=3)).isoformat()}
    # 代理人只能是同级或上级：下属不行
    r = org.post("lead_a", "/api/delegates", {"agent_id": ref.user("a1"), **span})
    assert r.status_code == 400
    org.ok(org.post("lead_a", "/api/delegates", {"agent_id": ref.user("lead_b"), **span}))
    req = make_req(org, ref, who="a1")
    out = org.ok(org.post("lead_b", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert out["decided_as"] == "DELEGATE"
    # 下属不能当代理人（因此代理人永远不会审到自己的申请）
    assert org.post("head", "/api/delegates", {"agent_id": ref.user("keeper"), **span}).status_code == 400
    # 上级可以当代理人
    org.ok(org.post("lead_a", "/api/delegates", {"agent_id": ref.user("head"), **span}))


def test_manager_submitting_for_report_cannot_review_even_as_delegate(org, ref):
    # 主审上移后，即使管理员把使用人和代提交人都指定为代理，也不能向他们派审。
    for who in ("a1", "lead_a"):
        org.ok(org.post("admin", "/api/delegates", {
            "principal_id": ref.user("head"), "agent_id": ref.user(who),
            "start_at": clock.now().isoformat(), "end_at": (clock.now() + timedelta(days=2)).isoformat(),
        }))
    req = make_req(org, ref, who="lead_a", user_id=ref.user("a1"))
    assert req["approver"] == "负责人" and req["approval_delegates"] == []
    path = f"/api/requisitions/{req['id']}/decide"
    for who in ("a1", "lead_a"):
        assert org.ok(org.get(who, "/api/requisitions?scope=approve")) == []
        assert org.ok(org.get(who, "/api/todos?kind=APPROVE")) == []
        assert org.post(who, path, {"approve": True}).status_code == 403
    assert org.ok(org.post("head", path, {"approve": True}))["decided_by"] == "负责人"


def test_bind_requires_approval_and_sign_rules(org, ref):
    req = make_req(org, ref, who="a1")
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], erp_doc_status="A", remark=req["no"])
    bind = {"req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"], "expected_qty": doc["lines"][0]["qty"]}
    r = org.post("keeper", "/api/erp/bind", bind)
    assert r.status_code == 400 and "审核" in r.json()["detail"]
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    sug = org.ok(org.get("keeper", "/api/erp/suggestions"))
    assert sug and sug[0]["req_no"] == req["no"]
    # 必须先接单才能手工绑定
    r_unclaimed = org.post("keeper", "/api/erp/bind", bind)
    assert r_unclaimed.status_code == 400 and "接单" in r_unclaimed.json()["detail"]
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    line = org.ok(org.post("keeper", "/api/erp/bind", bind))
    assert line["status"] == "S0"
    # 未审核不能签收；代签不允许；必须拍照
    assert "审核" in org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("a1")]}).json()["detail"]
    org.ok(org.post("keeper", f"/api/erp/docs/{doc['id']}/erp-status", {"erp_doc_status": "C", "erp_cancel_status": "A"}))
    assert org.post("lead_a", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("lead_a")]}).status_code == 403
    assert org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": []}).status_code == 400
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("a1")]}))
    assert out["status"] == "S1" and out["balance"] == "10"


# ------------------------------------------------------------------ 使用、损耗、代登
def test_consume_loss_and_proxy(org, ref):
    line = issue(org, ref)
    lid = line["id"]
    p = org.photo("a1")
    assert org.post("a1", f"/api/lines/{lid}/consume", {"qty": 11, "dest": "D01", "ship_no": "XSCK-T001", "photos": [p]}).status_code == 400
    assert org.post("a1", f"/api/lines/{lid}/consume", {"qty": 1, "dest": "D05", "photos": [p]}).status_code == 400
    assert org.post("a1", f"/api/lines/{lid}/consume",
                    {"qty": 1, "is_loss": True, "loss_reason": "L5", "photos": [p]}).status_code == 400
    out = org.ok(org.post("a1", f"/api/lines/{lid}/consume", {"qty": 4, "dest": "D02", "photos": [p]}))
    assert out["status"] == "S2" and out["balance"] == "6"
    out = org.ok(org.post("a1", f"/api/lines/{lid}/consume",
                          {"qty": 0.7, "is_loss": True, "loss_reason": "L1", "photos": [p]}))
    assert out["loss"] == "0.7" and out["balance"] == "5.3"
    # 同组成员可代登并留痕通知；其他组成员不行
    out = org.ok(org.post("a2", f"/api/lines/{lid}/consume", {"qty": 1, "dest": "D01", "ship_no": "XSCK-T001", "photos": [org.photo("a2")]}))
    assert "代录" in out["flags"]
    todos = org.ok(org.get("a1", "/api/todos"))
    assert any("代您登记" in t["title"] for t in todos)
    assert org.post("b1", f"/api/lines/{lid}/consume",
                    {"qty": 1, "dest": "D01", "ship_no": "XSCK-T001", "photos": [org.photo("b1")]}).status_code == 403
    dash = org.ok(org.get("head", "/api/reports/dashboard"))
    assert dash["gate"]["proxy_rate"] > 0


# ------------------------------------------------------------------ 拆分换码
def test_split_conservation_and_codes(org, ref):
    line = issue(org, ref, qty=1)
    lid, old_code = line["id"], line["code"]
    p = org.photo("a1")
    r = org.post("a1", f"/api/lines/{lid}/split", {"pieces": [0.5, 0.4], "loss_qty": 0.2, "loss_reason": "L1", "photos": [p]})
    assert r.status_code == 400  # 0.5+0.4+0.2 > 1
    out = org.ok(org.post("a1", f"/api/lines/{lid}/split",
                          {"pieces": [0.4], "loss_qty": 0.3, "loss_reason": "L2", "photos": [p]}))
    assert out["balance"] == "0.3" and out["code"] != old_code
    assert out["result"]["remainder"] == "0.300"
    child_code = out["result"]["children"][0]
    # 原码失效
    r = org.get("a1", f"/api/lines/by-code/{old_code}")
    assert r.status_code == 400 and "B4" in r.json()["detail"]
    child = org.ok(org.get("a1", f"/api/lines/by-code/{child_code}"))
    assert child["level"] == 2 and child["balance"] == "0.4" and child["status"] == "S1"
    # 第二层再拆一次 → 第三层；第三层不能再拆
    c2 = org.ok(org.post("a1", f"/api/lines/{child['id']}/split", {"pieces": [0.1], "photos": [p]}))
    grand = org.ok(org.get("a1", f"/api/lines/by-code/{c2['result']['children'][0]}"))
    assert grand["level"] == 2 and grand["codes"][0]["layer"] == 3
    r = org.post("a1", f"/api/lines/{grand['id']}/split", {"pieces": [0.05], "photos": [p]})
    assert r.status_code == 400 and "第三层" in r.json()["detail"]


# ------------------------------------------------------------------ 暂存与转交
def test_hold_move_and_transfer(org, ref):
    line = issue(org, ref)
    lid = line["id"]
    p = org.photo("a1")
    assert org.post("a1", f"/api/lines/{lid}/move", {"location_id": ref.location("LOC-A3")}).status_code == 400
    out = org.ok(org.post("a1", f"/api/lines/{lid}/hold", {"location_id": ref.location("LOC-A3"), "photos": [p]}))
    assert out["status"] == "S3" and out["balance"] == "10"
    assert org.post("a1", f"/api/lines/{lid}/hold",
                    {"location_id": ref.location("LOC-B4"), "photos": [p]}).status_code == 400
    out = org.ok(org.post("a1", f"/api/lines/{lid}/move", {"location_id": ref.location("LOC-B4")}))
    assert out["location"] == "B栋4F产线3号工位"
    # 转交：确认前不生效
    out = org.ok(org.post("a1", f"/api/lines/{lid}/transfer", {"to_user_id": ref.user("b1"), "reason": "交实验"}))
    assert out["holder"] == "组员甲一" and out["pending_transfer"]["to_user"] == "组员乙一"
    eid = out["pending_transfer"]["id"]
    assert org.post("a1", f"/api/transfers/{eid}/decide?accept=true").status_code == 403
    out = org.ok(org.post("b1", f"/api/transfers/{eid}/decide?accept=true"))
    assert out["holder"] == "组员乙一" and out["status"] == "S4"
    # 责任随新持有人：原持有人不能再操作（不同组）
    assert org.post("a1", f"/api/lines/{lid}/consume", {"qty": 1, "dest": "D01", "ship_no": "XSCK-T001", "photos": [p]}).status_code == 403


def test_overdue_blocks_hold(org, ref):
    line = issue(org, ref, expected_return=(clock.today() + timedelta(days=1)).isoformat())
    clock.advance(timedelta(days=3))
    out = org.ok(org.get("a1", f"/api/lines/{line['id']}"))
    assert out["status"] == "S5"
    r = org.post("a1", f"/api/lines/{line['id']}/hold", {"location_id": ref.location("LOC-A3"), "photos": [org.photo("a1")]})
    assert r.status_code == 400 and "超期" in r.json()["detail"]


# ------------------------------------------------------------------ 退库（多对多）与对账
def test_return_many_to_many_and_recon(org, ref):
    l1 = issue(org, ref, qty=10)
    l2 = issue(org, ref, qty=6)
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/return", {"qty": 4}))
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/return", {"qty": 6}))
    org.ok(org.post("a1", f"/api/lines/{l2['id']}/return", {"qty": 5}))
    out = org.ok(org.get("a1", f"/api/lines/{l1['id']}"))
    assert out["balance"] == "0" and out["status"] == "S6"  # 已退但未挂 ERP 单
    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    assert len(pending) == 3
    ev_ids = [p["event_id"] for p in pending]
    # 第一张退料单 8 米：按时间先进先出，全摊在第一张领料单的两次退库上，不算跨单
    t1 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 8}])
    res = org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": t1["id"], "event_ids": ev_ids}))
    assert not res["cross_doc"] and not res["leftover"]
    # 第二张退料单 8 米：摊到两张领料单（跨单），只剩 7 米可摊 → 退库单有未核销余量 1
    t2 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 8}])
    res = org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": t2["id"], "event_ids": ev_ids}))
    assert res["cross_doc"] and res["leftover"] == [{"line_no": 1, "unallocated": "1.000"}]
    assert org.ok(org.get("a1", f"/api/lines/{l1['id']}"))["status"] == "S7"
    # 对账检出 l1 关联的退库单缺源单号（SRC_MISSING）
    l1_rec = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == l1["_doc"]["no"])
    assert l1_rec["src_ok"] is False and l1_rec["check_status"] == "SRC_MISMATCH"
    org.ok(org.post("keeper", f"/api/recon/docs/{l1_rec['id']}/confirm", {"note": "多单合并退库已核实"}))
    org.ok(org.post("fin", f"/api/recon/docs/{l1_rec['id']}/close", {"note": "财务复核同意关账"}))


def test_close_requires_balanced_books(org, ref):
    req = make_req(org, ref)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])
    assert org.ok(org.get("fin", "/api/recon/docs?period=2026-11")) == []
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"], "expected_qty": doc["lines"][0]["qty"],
    }))
    clock.set_now(datetime(2026, 12, 2, 10, 0))
    assert org.post("keeper", "/api/recon/close/2026-11").status_code == 403  # 仅财务
    r = org.post("fin", "/api/recon/close/2026-11")
    assert r.status_code == 400 and "未逐单关账" in r.json()["detail"]
    recons = org.ok(org.get("fin", "/api/recon/docs?period=2026-11"))
    assert len(recons) == 1 and recons[0]["check_status"] == "IN_USE"
    # 已绑定且无核对异常，仍要先逐单关账。
    close_all_recon_docs(org, period="2026-11")
    org.ok(org.post("fin", "/api/recon/close/2026-11"))
    # 已关账月份不能再录单
    r = org.post("keeper", "/api/erp/docs", {"no": "LL-X", "doc_type": "LL", "doc_date": "2026-11-20",
                                             "erp_doc_status": "C", "erp_cancel_status": "A",
                                             "lines": [{"material_code": "M-CABLE", "qty": 1}]})
    assert "关账" in r.json()["detail"]


# ------------------------------------------------------------------ 报废两条路（残料直接损耗清零；整件报废统一走退库单 TL）
def test_scrap_residue_and_whole(org, ref):
    l1 = issue(org, ref, qty=1)
    p = org.photo("a1")
    org.ok(org.post("a1", f"/api/lines/{l1['id']}/consume", {"qty": 0.7, "dest": "D01", "ship_no": "XSCK-T001", "photos": [p]}))
    out = org.ok(org.post("a1", f"/api/lines/{l1['id']}/scrap", {"mode": "RESIDUE", "photos": [p]}))
    assert out["status"] == "S7" and out["loss"] == "0.3"  # 残料不开退库单，直接结案
    assert out["codes"][0]["state"] == "B5"
    l2 = issue(org, ref, qty=5)
    # 整件报废箱号改为选填，归口至退库待核销列表，统一用退库单（其他入库单 TL）核销
    out = org.ok(org.post("a1", f"/api/lines/{l2['id']}/scrap",
                          {"mode": "WHOLE", "qty": 5, "reason": "F01", "photos": [p]}))
    assert out["status"] == "S6" and out["codes"][0]["state"] == "B7"
    pending = org.ok(org.get("keeper", "/api/returns/pending?kind=SCRAP"))
    assert len(pending) == 1 and pending[0]["return_kind"] == "SCRAP"
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 5, "src_bill_no": l2["_doc"]["no"]}])
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": tl["id"], "event_ids": [pending[0]["event_id"]]}))
    assert org.ok(org.get("a1", f"/api/lines/{l2['id']}"))["status"] == "S7"
    obs = org.ok(org.get("head", "/api/reports/dashboard"))["observe"]
    assert obs["scrap_doc_rate"] == 100.0


# ------------------------------------------------------------------ 紧急领用已移除
def test_urgent_feature_removed(org, ref):
    req = make_req(org, ref)
    assert "urgent" not in req and "urgent_note" not in req
    assert org.post("keeper", f"/api/requisitions/{req['id']}/urgent-handover/{req['items'][0]['id']}").status_code == 404
    assert all(r["id"] != req["id"] for r in org.ok(org.get("keeper", "/api/requisitions?scope=issue")))


# ------------------------------------------------------------------ 审核时限
def test_approval_reminder_and_escalation(org, ref):
    req = make_req(org, ref)
    path = f"/api/requisitions/{req['id']}/decide"
    clock.advance(timedelta(hours=4, minutes=1))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert any("4 小时" in t["title"] for t in org.ok(org.get("lead_a", "/api/todos")))
    assert org.ok(org.get("head", "/api/requisitions?scope=approve")) == []
    assert org.post("head", path, {"approve": True}).status_code == 403
    clock.advance(timedelta(hours=20))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert any("升级" in t["title"] for t in org.ok(org.get("head", "/api/todos")))
    for who in ("lead_a", "head"):
        assert [r["id"] for r in org.ok(org.get(who, "/api/requisitions?scope=approve"))] == [req["id"]]
    assert org.post("vp", path, {"approve": True}).status_code == 403
    out = org.ok(org.post("head", path, {"approve": True}))
    assert out["decided_as"] == "ESCALATED"
    assert org.post("lead_a", path, {"approve": True}).status_code == 400


# ------------------------------------------------------------------ 超期冻结与长周期
def test_freeze_and_unfreeze(org, ref):
    issue(org, ref, expected_return=(clock.today() + timedelta(days=1)).isoformat())
    clock.advance(timedelta(days=17))
    org.ok(org.post("admin", "/api/admin/jobs/daily"))
    me = org.ok(org.get("a1", "/api/auth/me"))
    assert me["frozen"]
    r = org.post("a1", "/api/requisitions", {"project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "x",
                                             "expected_return": "2027-01-30",
                                             "items": [{"material_id": ref.material("M-CABLE"), "qty": 1}]})
    assert "冻结" in r.json()["detail"]
    assert org.post("lead_b", f"/api/users/{ref.user('a1')}/unfreeze").status_code == 403
    org.ok(org.post("lead_a", f"/api/users/{ref.user('a1')}/unfreeze"))
    org.ok(org.post("admin", "/api/admin/jobs/daily"))  # 刚解冻的 14 天内不重复冻结
    assert not org.ok(org.get("a1", "/api/auth/me"))["frozen"]


def test_long_cycle_quarterly_confirm_and_renew(org, ref):
    line = issue(org, ref, long_cycle=True, long_cycle_months=3,
                 expected_return=(clock.today() + timedelta(days=60)).isoformat())
    assert "长周期" in line["flags"][0]
    # 超期也不触发 2 周冻结
    clock.advance(timedelta(days=80))
    org.ok(org.post("admin", "/api/admin/jobs/daily"))
    assert not org.ok(org.get("a1", "/api/auth/me"))["frozen"]
    # 季度确认任务，7 天内未确认 → 按标准类
    org.ok(org.post("admin", "/api/admin/jobs/quarterly"))
    assert any(t["kind"] == "QCONFIRM" for t in org.ok(org.get("a1", "/api/todos")))
    clock.advance(timedelta(days=8))
    org.ok(org.post("admin", "/api/admin/jobs/daily"))
    assert "已按标准类" in org.ok(org.get("a1", f"/api/lines/{line['id']}"))["flags"][0]
    # 续期：直属上级审核
    org.ok(org.post("a1", f"/api/lines/{line['id']}/renew", {"months": 6, "reason": "项目延期"}))
    reqs = org.ok(org.get("lead_a", "/api/line-requests"))
    assert reqs and reqs[0]["etype"] == "RENEW"
    assert org.post("a1", f"/api/line-requests/{reqs[0]['id']}/decide", {"approve": True}).status_code == 403
    org.ok(org.post("lead_a", f"/api/line-requests/{reqs[0]['id']}/decide", {"approve": True}))
    out = org.ok(org.get("a1", f"/api/lines/{line['id']}"))
    assert out["status"] != "S5" and out["due_date"] > clock.today().isoformat()


# ------------------------------------------------------------------ 冲销（两人）
def test_reversal_two_person(org, ref):
    line = issue(org, ref)
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {"qty": 3, "dest": "D01", "ship_no": "XSCK-T001", "photos": [org.photo("a1")]}))
    ev = [e for e in out["events"] if e["etype"] == "CONSUME"][0]
    assert org.post("a1", "/api/reversals", {"event_id": ev["id"], "reason": "数量错"}).status_code == 403
    rev = org.ok(org.post("keeper", "/api/reversals", {"event_id": ev["id"], "reason": "数量错登"}))
    assert org.ok(org.get("a1", f"/api/lines/{line['id']}"))["balance"] == "7"  # 待复核不生效
    org.ok(org.post("admin", f"/api/reversals/{rev['id']}/decide", {"approve": True}))
    assert org.ok(org.get("a1", f"/api/lines/{line['id']}"))["balance"] == "10"


# ------------------------------------------------------------------ 离职卡点、字典变更、权限
def test_deactivate_requires_clearance(org, ref):
    issue(org, ref)
    body = {"username": "a1", "name": "组员甲一", "manager_id": ref.user("lead_a"), "roles": ["USER"], "active": False}
    r = org.c.put(f"/api/users/{ref.user('a1')}", json=body, headers=org._h("admin"))
    assert r.status_code == 400 and "清零" in r.json()["detail"]
    assert not org.ok(org.get("lead_a", f"/api/users/{ref.user('a1')}/clearance"))["clear"]


def test_dict_change_needs_vp(org):
    c = org.ok(org.post("admin", "/api/dict-changes", {"dict_type": "LOSS_REASON", "action": "ADD", "code": "L6",
                                                       "name": "运输损坏", "reason": "季度复盘新增"}))
    assert org.post("keeper", f"/api/dict-changes/{c['id']}/decide?approve=true").status_code == 403
    org.ok(org.post("vp", f"/api/dict-changes/{c['id']}/decide?approve=true"))
    assert any(d["code"] == "L6" for d in org.ok(org.get("a1", "/api/dicts"))["LOSS_REASON"])


def test_visibility_scope(org, ref):
    line = issue(org, ref)
    assert org.get("a2", f"/api/lines/{line['id']}").status_code == 200  # 本组只读
    assert org.get("b1", f"/api/lines/{line['id']}").status_code == 403  # 其他组
    assert org.get("head", f"/api/lines/{line['id']}").status_code == 200  # 下属逐级
    assert len(org.ok(org.get("lead_b", "/api/lines"))) == 0

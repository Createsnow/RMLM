"""系统管理员（ADMIN）具备所有业务与管理功能权限；其他角色原有权限与限制保持不变。"""
from datetime import datetime, timedelta

from sqlalchemy import select, text

from app import clock
from app import db as dbmod
from app.models import Material, Project, User
from app.security import hash_password

from .conftest import PW
from .helpers import erp_doc, issue, make_req


def test_admin_single_account_full_workflow(api):
    """仅有一个系统管理员账号时，单账号也可走通申请→自审→开单绑定→签收→耗用/退库/报废→冲销自复核→对账认领/调整/关闭→关账→字典变更自批准。"""
    with dbmod.SessionLocal() as db:
        db.execute(text("DELETE FROM users"))
        db.add(User(username="solo_admin", name="系统管理员", roles="ADMIN,USER",
                    password_hash=hash_password(PW), must_change_pw=False))
        p = Project(code="PDJ-SOLO", name="单账号测试项目", customer_code="C001")
        m = Material(code="M-SOLO", name="单账号测试料", spec="1m", unit="米", unit_price=10)
        db.add_all([p, m])
        db.flush()
        pid, mid = p.id, m.id
        from app.models import Location
        db.add(Location(code="BOX-SOLO", name="报废箱", kind="SCRAP_BOX"))
        db.commit()

    # 1. 提交申请（无其他上级/VP 时自动回退本人）并在「待我审核」中自审
    req = api.ok(api.post("solo_admin", "/api/requisitions", {
        "project_id": pid, "reason_code": "R01", "remark": "单账号测试",
        "expected_return": (clock.today() + timedelta(days=10)).isoformat(),
        "items": [{"material_id": mid, "qty": 10}],
    }))
    assert any(r["id"] == req["id"] for r in api.ok(api.get("solo_admin", "/api/requisitions?scope=approve")))
    detail = api.ok(api.get("solo_admin", f"/api/requisitions/{req['id']}"))
    assert detail["can_approve"] is True and detail["can_cancel"] is True
    decided = api.ok(api.post("solo_admin", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert decided["status"] == "APPROVED" and decided["decided_as"] == "ADMIN"

    # 2. 出库开单：scope=issue、suggestions、bind
    assert any(r["id"] == req["id"] for r in api.ok(api.get("solo_admin", "/api/requisitions?scope=issue")))
    ll = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "QTCK-SOLO-001", "doc_type": "LL", "doc_date": clock.today().isoformat(), "posted": True,
        "remark": req["no"], "lines": [{"material_code": "M-SOLO", "qty": 10}],
    }))
    sugs = api.ok(api.get("solo_admin", "/api/erp/suggestions"))
    assert any(x["erp_line_id"] == ll["lines"][0]["id"] for x in sugs)
    line = api.ok(api.post("solo_admin", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": ll["lines"][0]["id"],
    }))

    # 3. 签收、耗用、冲销发起 + 自复核
    line = api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/sign", {"photos": [api.photo("solo_admin")]}))
    assert line["actions"]["reversal"] is True
    out = api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/consume", {
        "qty": 3, "dest": "D01", "ship_no": "XSCK-SOLO-1", "photos": [api.photo("solo_admin")],
    }))
    ev = [e for e in out["events"] if e["etype"] == "CONSUME"][0]
    rev = api.ok(api.post("solo_admin", "/api/reversals", {"event_id": ev["id"], "reason": "测试自发起自复核"}))
    assert any(t["kind"] == "REVERSAL_REVIEW" for t in api.ok(api.get("solo_admin", "/api/todos")))
    api.ok(api.post("solo_admin", f"/api/reversals/{rev['id']}/decide", {"approve": True}))
    assert api.ok(api.get("solo_admin", f"/api/lines/{line['id']}"))["balance"] == "10"

    # 4. 退库分摊 + 实物收货确认 + 整件报废批次生成与核销
    out = api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/return", {"qty": 4, "photos": [api.photo("solo_admin")]}))
    ret_ev = [e for e in out["events"] if e["etype"] == "RETURN"][0]
    tl = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "QTRK-SOLO-001", "doc_type": "TL", "doc_date": clock.today().isoformat(), "posted": True,
        "lines": [{"material_code": "M-SOLO", "qty": 4}],
    }))
    api.ok(api.post("solo_admin", "/api/returns/allocate", {"erp_doc_id": tl["id"], "event_ids": [ret_ev["id"]]}))
    tl_recv = api.ok(api.post("solo_admin", f"/api/erp/docs/{tl['id']}/receive"))
    assert tl_recv["received"] is True

    api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/scrap", {
        "mode": "WHOLE", "qty": 6, "reason": "F01", "box": "BOX-SOLO", "photos": [api.photo("solo_admin")],
    }))
    built = api.ok(api.post("solo_admin", "/api/scrap/batches/build"))
    assert len(built["created"]) == 1
    batch = api.ok(api.get("solo_admin", "/api/scrap/batches"))[0]
    bf = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "BF-SOLO-001", "doc_type": "BF", "doc_date": clock.today().isoformat(), "posted": True,
        "lines": [{"material_code": "M-SOLO", "qty": 6}],
    }))
    api.ok(api.post("solo_admin", f"/api/scrap/batches/{batch['id']}/bind?erp_doc_id={bf['id']}"))
    assert api.ok(api.post("solo_admin", f"/api/erp/docs/{bf['id']}/receive"))["received"] is True

    # 5. 对账差异：自认领 + 财务审核调整单 + 自关闭差异 + 关账
    ll_extra = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "QTCK-SOLO-DIFF", "doc_type": "LL", "doc_date": "2026-10-15", "posted": True,
        "lines": [{"material_code": "M-SOLO", "qty": 5}],
    }))
    api.ok(api.post("solo_admin", "/api/recon/run"))
    diff = next(d for d in api.ok(api.get("solo_admin", "/api/recon/diffs")) if d["erp_doc_no"] == ll_extra["no"])
    api.ok(api.post("solo_admin", f"/api/recon/diffs/{diff['id']}/claim"))
    tz = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "TZ-SOLO-001", "doc_type": "TZ", "doc_date": "2026-10-20", "posted": True,
        "ref_doc_no": ll_extra["no"], "lines": [{"material_code": "M-SOLO", "qty": -5, "ref_line_no": 1}],
    }))
    tz = api.ok(api.post("solo_admin", f"/api/erp/docs/{tz['id']}/finance-approve"))
    assert tz["finance_approved"] is True
    resolved = api.ok(api.post("solo_admin", f"/api/recon/diffs/{diff['id']}/resolve", {
        "reason_code": "C03", "method": "ADJUST", "ref": tz["no"],
    }))
    assert resolved["state"] == "RESOLVED"
    closed = api.ok(api.post("solo_admin", "/api/recon/close/2026-10"))
    assert closed["closed"] is True

    # 6. 字典变更提出 + 自批准
    dc = api.ok(api.post("solo_admin", "/api/dict-changes", {
        "dict_type": "LOSS_REASON", "action": "ADD", "code": "L9", "name": "单账号新增", "reason": "验证全权限",
    }))
    api.ok(api.post("solo_admin", f"/api/dict-changes/{dc['id']}/decide?approve=true"))
    assert any(x["code"] == "L9" for x in api.ok(api.get("solo_admin", "/api/dicts"))["LOSS_REASON"])


def test_admin_org_and_proxy_operations_across_users(org, ref):
    """系统管理员可审核/撤回他人申请、审批他人续期/改归还日、查看全员团队并解冻、代签收、代确认/撤回/指派转交、管理代理。"""
    # 1. 审核与撤回他人待审领料申请
    req1 = make_req(org, ref, who="a1")
    req2 = make_req(org, ref, who="b1")
    approve_ids = {r["id"] for r in org.ok(org.get("admin", "/api/requisitions?scope=approve"))}
    assert {req1["id"], req2["id"]} <= approve_ids
    d1 = org.ok(org.get("admin", f"/api/requisitions/{req1['id']}"))
    assert d1["can_approve"] is True and d1["can_cancel"] is True
    org.ok(org.post("admin", f"/api/requisitions/{req1['id']}/decide", {"approve": True}))
    org.ok(org.post("admin", f"/api/requisitions/{req2['id']}/cancel"))
    assert org.ok(org.get("admin", f"/api/requisitions/{req2['id']}"))["status"] == "CANCELLED"

    # 2. 代签收（单行与整单）+ 代操作 + 审批他人改归还日申请
    line = issue(org, ref, who="a1", sign=False)
    detail = org.ok(org.get("admin", f"/api/lines/{line['id']}"))
    assert detail["actions"]["sign"] is True
    scan_doc = org.ok(org.get("admin", f"/api/scan/{line['_doc']['no']}"))
    assert scan_doc["to_sign"] == 1
    signed = org.ok(org.post("admin", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("admin")]}))
    assert signed["signed"] is True and signed["holder_id"] == ref.user("a1")
    sign_ev = [e for e in signed["events"] if e["etype"] == "SIGN"][0]
    assert sign_ev["is_proxy"] is True

    # 管理员整单代签收他人名下多条待签收行
    req_b = make_req(org, ref, who="a2", items=[
        {"material_id": ref.material("M-CABLE"), "qty": 5},
        {"material_id": ref.material("M-MPO"), "qty": 2},
    ])
    org.ok(org.post("admin", f"/api/requisitions/{req_b['id']}/decide", {"approve": True}))
    doc_b = erp_doc(org, "LL", [
        {"material_code": "M-CABLE", "qty": 5},
        {"material_code": "M-MPO", "qty": 2},
    ], remark=req_b["no"])
    bl1 = org.ok(org.post("admin", "/api/erp/bind", {"req_item_id": req_b["items"][0]["id"], "erp_line_id": doc_b["lines"][0]["id"]}))
    bl2 = org.ok(org.post("admin", "/api/erp/bind", {"req_item_id": req_b["items"][1]["id"], "erp_line_id": doc_b["lines"][1]["id"]}))
    assert org.ok(org.get("admin", f"/api/scan/{doc_b['no']}"))["to_sign"] == 2
    bres = org.ok(org.post("admin", "/api/lines/batch-sign", {
        "line_ids": [bl1["id"], bl2["id"]], "photos": [org.photo("admin")], "note": "管理员整单代签收",
    }))
    assert bres["signed"] == 2
    assert org.ok(org.get("admin", f"/api/lines/{bl1['id']}"))["signed"] is True

    # 管理员代登记改归还日并审批通过
    new_date = (clock.today() + timedelta(days=45)).isoformat()
    org.ok(org.post("admin", f"/api/lines/{line['id']}/due-change", {"new_date": new_date, "reason": "延期"}))
    lreqs = org.ok(org.get("admin", "/api/line-requests"))
    assert len(lreqs) == 1
    org.ok(org.post("admin", f"/api/line-requests/{lreqs[0]['id']}/decide", {"approve": True}))
    assert org.ok(org.get("admin", f"/api/lines/{line['id']}"))["due_date"] == new_date

    # 3. 外部转交指派、管理员代确认转交（持有人应变为受让人 b1 而非 admin）、撤回转交
    tr_ext = org.ok(org.post("a1", f"/api/lines/{line['id']}/transfer", {"external_name": "外部工程师", "reason": "测试"}))
    ext_id = tr_ext["pending_transfer"]["id"]
    assert org.ok(org.get("admin", f"/api/lines/{line['id']}"))["actions"]["assign_transfer"] is True
    assigned = org.ok(org.post("admin", f"/api/transfers/{ext_id}/assign?to_user_id={ref.user('b1')}"))
    new_tr_id = assigned["pending_transfer"]["id"]
    assert org.ok(org.get("admin", f"/api/lines/{line['id']}"))["actions"]["confirm_transfer"] is True
    confirmed = org.ok(org.post("admin", f"/api/transfers/{new_tr_id}/decide?accept=true"))
    assert confirmed["holder_id"] == ref.user("b1")  # 持有人变更为受让人 b1，而非代确认的 admin
    ok_ev = [e for e in confirmed["events"] if e["etype"] == "TRANSFER_OK"][0]
    assert ok_ev["is_proxy"] is True

    tr2 = org.ok(org.post("b1", f"/api/lines/{line['id']}/transfer", {"to_user_id": ref.user("a2"), "reason": "再转交"}))
    assert org.ok(org.get("admin", f"/api/lines/{line['id']}"))["actions"]["cancel_transfer"] is True
    org.ok(org.post("admin", f"/api/transfers/{tr2['pending_transfer']['id']}/cancel"))
    assert org.ok(org.get("admin", f"/api/lines/{line['id']}"))["pending_transfer"] is None

    # 4. 我的团队：系统管理员可见全员并解冻任意冻结账号
    team = org.ok(org.get("admin", "/api/org/team"))
    sub_ids = {u["id"] for u in team["subordinates"]}
    assert {ref.user("a1"), ref.user("b1"), ref.user("keeper")} <= sub_ids
    with dbmod.SessionLocal() as db:
        db.get(User, ref.user("a1")).frozen = True
        db.commit()
    assert org.post("lead_b", f"/api/users/{ref.user('a1')}/unfreeze").status_code == 403
    unfrozen = org.ok(org.post("admin", f"/api/users/{ref.user('a1')}/unfreeze"))
    assert unfrozen["frozen"] is False

    # 5. 代理审核：系统管理员可设置任意代理人，也可查看并提前结束他人的代理
    span = {"start_at": "2026-11-01T00:00:00", "end_at": "2026-11-10T00:00:00"}
    d_admin = org.ok(org.post("admin", "/api/delegates", {"agent_id": ref.user("keeper"), **span}))
    d_lead = org.ok(org.post("lead_a", "/api/delegates", {"agent_id": ref.user("lead_b"), **span}))
    all_dels = org.ok(org.get("admin", "/api/delegates"))
    assert {d_admin["id"], d_lead["id"]} <= {d["id"] for d in all_dels}
    assert org.c.delete(f"/api/delegates/{d_lead['id']}", headers=org._h("b1")).status_code == 403
    org.ok(org.c.delete(f"/api/delegates/{d_lead['id']}", headers=org._h("admin")))


def test_non_admin_restrictions_unchanged(org, ref):
    """其他角色的权限边界保持不变。"""
    req = make_req(org, ref, who="a1")
    assert org.post("a1", f"/api/requisitions/{req['id']}/decide", {"approve": True}).status_code == 403
    assert org.post("keeper", f"/api/requisitions/{req['id']}/decide", {"approve": True}).status_code == 403
    assert org.get("a1", "/api/requisitions?scope=issue").status_code == 403
    assert org.post("a1", "/api/scrap/batches/build").status_code == 403
    assert org.post("keeper", "/api/recon/close/2026-10").status_code == 403
    assert org.post("vp", "/api/recon/close/2026-10").status_code == 403

    ll = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])
    tz = erp_doc(org, "TZ", [{"material_code": "M-CABLE", "qty": -5, "ref_line_no": 1}], ref_doc_no=ll["no"])
    assert org.post("keeper", f"/api/erp/docs/{tz['id']}/finance-approve").status_code == 403
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 5}])
    assert org.post("fin", f"/api/erp/docs/{tl['id']}/receive").status_code == 403
    assert org.ok(org.post("keeper", f"/api/erp/docs/{tl['id']}/receive"))["received"] is True

    # 领料专员代签收仍被拒绝
    line = issue(org, ref, who="a1", sign=False)
    assert org.post("keeper", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("keeper")]}).status_code == 403


def test_admin_modify_disable_delete_other_accounts(org, ref):
    """系统管理员可修改、停用/启用、删除其他账户；不可停用/删除本人或取消本人管理员角色；已有业务记录的账号不可删除。"""
    from app.models import Delegate, Todo
    from app.services.common import add_todo

    admin_id = ref.user("admin")
    admin2_id = ref.user("admin2")
    b1_id = ref.user("b1")
    lead_b_id = ref.user("lead_b")

    # 1. 非管理员无权修改、停用、删除其他账户
    assert org.c.put(f"/api/users/{b1_id}", headers=org._h("a1"),
                     json={"username": "b1", "name": "改名", "roles": ["USER"], "active": True}).status_code == 403
    assert org.post("a1", f"/api/users/{b1_id}/active", {"active": False}).status_code == 403
    assert org.c.delete(f"/api/users/{b1_id}", headers=org._h("a1")).status_code == 403

    # 2. 本人保护：不能停用/删除当前登录账号，不能取消当前登录账号的系统管理员角色
    assert org.c.put(f"/api/users/{admin_id}", headers=org._h("admin"),
                     json={"username": "admin", "name": "管理员", "roles": ["USER", "ADMIN"], "active": False}).status_code == 400
    assert org.c.put(f"/api/users/{admin_id}", headers=org._h("admin"),
                     json={"username": "admin", "name": "管理员", "roles": ["USER"], "active": True}).status_code == 400
    assert org.post("admin", f"/api/users/{admin_id}/active", {"active": False}).status_code == 400
    assert org.c.delete(f"/api/users/{admin_id}", headers=org._h("admin")).status_code == 400

    # 3. 修改其他账户（含账号名、姓名、岗位、工号、企微号、角色、重置密码）
    b1_old_tok = org.login("b1")
    updated = org.ok(org.c.put(f"/api/users/{b1_id}", headers=org._h("admin"), json={
        "username": "b1_new", "name": "乙一改名", "title": "高级工程师", "emp_no": "E009",
        "wecom_userid": "wx_b1_new", "manager_id": lead_b_id, "roles": ["USER", "KEEPER"],
        "password": "NewPass#2026", "active": True,
    }))
    assert updated["username"] == "b1_new" and updated["name"] == "乙一改名"
    assert updated["title"] == "高级工程师" and updated["emp_no"] == "E009" and updated["wecom_userid"] == "wx_b1_new"
    assert set(updated["roles"]) == {"USER", "KEEPER"}
    # 旧凭证失效、旧账号名无法登录、新账号名+新密码可登录
    assert org.c.get("/api/auth/me", headers={"Authorization": f"Bearer {b1_old_tok}"}).status_code == 401
    assert org.c.post("/api/auth/login", json={"username": "b1", "password": "NewPass#2026"}).status_code == 401
    b1_new_tok = org.ok(org.c.post("/api/auth/login", json={"username": "b1_new", "password": "NewPass#2026"}))["token"]
    assert org.c.get("/api/auth/me", headers={"Authorization": f"Bearer {b1_new_tok}"}).status_code == 200
    # 账号名重复 / 为空拦截
    assert org.c.put(f"/api/users/{b1_id}", headers=org._h("admin"),
                     json={"username": "a1", "name": "乙一改名", "roles": ["USER"], "active": True}).status_code == 400
    assert org.c.put(f"/api/users/{b1_id}", headers=org._h("admin"),
                     json={"username": "   ", "name": "乙一改名", "roles": ["USER"], "active": True}).status_code == 400

    # 4. 停用与重新启用其他账户（含对其他管理员账号生效）
    res = org.ok(org.post("admin", f"/api/users/{b1_id}/active", {"active": False}))
    assert res["active"] is False
    assert org.c.get("/api/auth/me", headers={"Authorization": f"Bearer {b1_new_tok}"}).status_code == 401
    assert org.c.post("/api/auth/login", json={"username": "b1_new", "password": "NewPass#2026"}).status_code == 401
    assert all(u["id"] != b1_id for u in org.ok(org.get("admin", "/api/users")))
    assert any(u["id"] == b1_id and not u["active"] for u in org.ok(org.get("admin", "/api/users?include_inactive=true")))
    res = org.ok(org.post("admin", f"/api/users/{b1_id}/active", {"active": True}))
    assert res["active"] is True
    assert org.c.post("/api/auth/login", json={"username": "b1_new", "password": "NewPass#2026"}).status_code == 200

    # 名下有未清零结存时停用仍受离职卡点约束
    issue(org, ref, who="a1")
    r_block = org.post("admin", f"/api/users/{ref.user('a1')}/active", {"active": False})
    assert r_block.status_code == 400 and "清零" in r_block.json()["detail"]

    # 5. 删除其他账户：已有业务记录不可删除（提示改用停用）
    r_del_biz = org.c.delete(f"/api/users/{ref.user('a1')}", headers=org._h("admin"))
    assert r_del_biz.status_code == 400 and "业务记录" in r_del_biz.json()["detail"] and "停用" in r_del_biz.json()["detail"]

    # 6. 删除无业务记录的其他账户（自动清理其待办、代理并解除下属直属上级引用）
    lead_b_tok = org.login("lead_b")
    org.ok(org.post("lead_b", "/api/delegates", {
        "agent_id": ref.user("head"), "start_at": "2026-11-01T00:00:00", "end_at": "2026-11-10T00:00:00",
    }))
    with dbmod.SessionLocal() as db:
        add_todo(db, lead_b_id, "NOTICE", "测试通知", notice=True)
        add_todo(db, admin_id, "OFFBOARD", "关于该用户的待办", "user", lead_b_id)
        db.commit()
    assert org.ok(org.c.delete(f"/api/users/{lead_b_id}", headers=org._h("admin"))) == {"ok": True}
    assert org.c.get("/api/auth/me", headers={"Authorization": f"Bearer {lead_b_tok}"}).status_code == 401
    with dbmod.SessionLocal() as db:
        assert db.get(User, lead_b_id) is None
        assert db.get(User, b1_id).manager_id is None
        assert db.scalar(select(Todo.id).where(Todo.user_id == lead_b_id)) is None
        assert db.scalar(select(Todo.id).where(Todo.ref_type == "user", Todo.ref_id == lead_b_id)) is None
        assert db.scalar(select(Delegate.id).where(Delegate.principal_id == lead_b_id)) is None

    # 可删除其他管理员账号，删除不存在账号返回 404
    assert org.ok(org.c.delete(f"/api/users/{admin2_id}", headers=org._h("admin"))) == {"ok": True}
    assert org.c.delete(f"/api/users/{admin2_id}", headers=org._h("admin")).status_code == 404

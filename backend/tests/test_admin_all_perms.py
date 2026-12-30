"""系统管理员（ADMIN）的业务与管理权限，以及本人单据的全流程办理。"""
import asyncio
from datetime import datetime, timedelta

from sqlalchemy import select, text

from app.core import clock
from app import db as dbmod
from app.db.models import Material, Project, User
from app.core.security import hash_password

from .conftest import PW
from .helpers import erp_doc, issue, make_req


def test_admin_full_workflow_with_self_review(api):
    """管理员可自审本人申请、开单、复核本人冲销、对账并关账。"""
    async def _seed_solo():
        async with dbmod.SessionLocal() as db:
            await db.execute(text("DELETE FROM users"))
            db.add(User(username="solo_admin", name="系统管理员", roles="ADMIN,USER",
                        password_hash=hash_password(PW)))
            db.add(User(username="reviewer", name="独立审核人", roles="USER,APPROVER",
                        password_hash=hash_password(PW)))
            p = Project(code="PDJ-SOLO", name="单账号测试项目")
            m = Material(code="M-SOLO", name="单账号测试料", spec="1m", unit="米", unit_price=10)
            db.add_all([p, m])
            await db.flush()
            p_id, m_id = p.id, m.id
            from app.db.models import Location
            db.add(Location(code="BOX-SOLO", name="报废箱", kind="SCRAP_BOX"))
            await db.commit()
            return p_id, m_id

    pid, mid = asyncio.run(_seed_solo())

    # 1. 管理员无直属上级时由独立审核人兜底，保留本人撤回权。
    req = api.ok(api.post("solo_admin", "/api/requisitions", {
        "project_id": pid, "reason_code": "R01", "remark": "单账号测试",
        "expected_return": (clock.today() + timedelta(days=10)).isoformat(),
        "items": [{"material_id": mid, "qty": 10}],
    }))
    assert req["approver"] == "独立审核人"
    for who in ("solo_admin", "reviewer"):
        pending, = api.ok(api.get(who, "/api/requisitions?scope=approve"))
        assert pending["id"] == req["id"] and pending["can_approve"]
    detail = api.ok(api.get("solo_admin", f"/api/requisitions/{req['id']}"))
    assert detail["can_approve"] and detail["can_cancel"]
    decided = api.ok(api.post("solo_admin", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert decided["status"] == "APPROVED" and decided["decided_by"] == "系统管理员"
    assert decided["decided_as"] == "SELF_REVIEW"
    assert not api.ok(api.get("reviewer", "/api/requisitions?scope=approve"))

    # 2. 出库开单：scope=issue、suggestions、bind
    assert any(r["id"] == req["id"] for r in api.ok(api.get("solo_admin", "/api/requisitions?scope=issue")))
    ll = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "QTCK-SOLO-001", "doc_type": "LL", "doc_date": clock.today().isoformat(),
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "remark": req["no"], "lines": [{"material_code": "M-SOLO", "qty": 10}],
    }))
    sugs = api.ok(api.get("solo_admin", "/api/erp/suggestions"))
    assert any(x["erp_line_id"] == ll["lines"][0]["id"] for x in sugs)
    api.ok(api.post("solo_admin", f"/api/requisitions/{req['id']}/issue-claim"))
    line = api.ok(api.post("solo_admin", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": ll["lines"][0]["id"],
        "expected_qty": ll["lines"][0]["qty"],
    }))

    # 3. 签收、耗用、冲销，唯一的关账复核人可处理自己发起的冲销。
    line = api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/sign", {"photos": [api.photo("solo_admin")]}))
    assert line["actions"]["reversal"] is True
    out = api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/consume", {
        "qty": 3, "dest": "D01", "ship_no": "XSCK-SOLO-1", "photos": [api.photo("solo_admin")],
    }))
    ev = [e for e in out["events"] if e["etype"] == "CONSUME"][0]
    rev = api.ok(api.post("solo_admin", "/api/reversals", {"event_id": ev["id"], "reason": "数量录入错误"}))
    assert any(t["kind"] == "REVERSAL_REVIEW" and t["ref_id"] == rev["id"]
               for t in api.ok(api.get("solo_admin", "/api/todos")))
    assert api.ok(api.get("solo_admin", "/api/reversals"))[0]["can_review"]
    reviewed = api.ok(api.post("solo_admin", f"/api/reversals/{rev['id']}/decide", {"approve": True}))
    assert reviewed["status"] == "EFFECTIVE"
    assert not any(t["kind"] == "REVERSAL_REVIEW" for t in api.ok(api.get("solo_admin", "/api/todos")))
    assert api.ok(api.get("solo_admin", f"/api/lines/{line['id']}"))["balance"] == "10"

    # 4. 退库分摊（良品退库 + 报废退库统一匹配单退库单 TL）+ 实物收货确认
    out = api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/return", {"qty": 4, "photos": [api.photo("solo_admin")]}))
    ret_ev = [e for e in out["events"] if e["etype"] == "RETURN"][0]
    out2 = api.ok(api.post("solo_admin", f"/api/lines/{line['id']}/scrap", {
        "mode": "WHOLE", "qty": 6, "reason": "F01", "photos": [api.photo("solo_admin")],
    }))
    scrap_ev = [e for e in out2["events"] if e["etype"] == "SCRAP"][0]
    tl = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "QTRK-SOLO-001", "doc_type": "TL", "doc_date": clock.today().isoformat(),
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-SOLO", "qty": 10, "src_bill_no": ll["no"]}],
    }))
    api.ok(api.post("solo_admin", "/api/returns/allocate", {"erp_doc_id": tl["id"], "event_ids": [ret_ev["id"], scrap_ev["id"]]}))
    tl_recv = api.ok(api.post("solo_admin", f"/api/erp/docs/{tl['id']}/receive"))
    assert tl_recv["received"] is True

    # 5. 单据对账确认 + 财务逐单关账 + 月末总关账
    ll_extra = api.ok(api.post("solo_admin", "/api/erp/docs", {
        "no": "QTCK-SOLO-DIFF", "doc_type": "LL", "doc_date": "2026-10-15",
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-SOLO", "qty": 5}],
    }))
    api.ok(api.post("solo_admin", "/api/recon/run"))
    docs = api.ok(api.get("solo_admin", "/api/recon/docs"))
    assert all(d["erp_doc_no"] != ll_extra["no"] for d in docs)
    rec = next(d for d in docs if d["erp_doc_no"] == ll["no"])
    api.ok(api.post("solo_admin", f"/api/recon/docs/{rec['id']}/confirm", {"note": "单账号核对确认"}))
    res_close = api.ok(api.post("solo_admin", f"/api/recon/docs/{rec['id']}/close", {"note": "单账号财务关账"}))
    assert res_close["state"] == "CLOSED"
    closed = api.ok(api.post("solo_admin", "/api/recon/close/2026-10"))
    assert closed["closed"] is True

    # 6. 字典变更提出 + 自批准
    dc = api.ok(api.post("solo_admin", "/api/dict-changes", {
        "dict_type": "LOSS_REASON", "action": "ADD", "code": "L9", "name": "单账号新增", "reason": "验证全权限",
    }))
    api.ok(api.post("solo_admin", f"/api/dict-changes/{dc['id']}/decide?approve=true"))
    assert any(x["code"] == "L9" for x in api.ok(api.get("solo_admin", "/api/dicts"))["LOSS_REASON"])


def test_admin_org_and_proxy_operations_across_users(org, ref):
    """系统管理员保留管理和代办权限，领料与延期审核按实际分派判定。"""
    # 1. 可查看和撤回他人待审领料申请，不能越过主审直接通过。
    req1 = make_req(org, ref, who="a1")
    req2 = make_req(org, ref, who="b1")
    approve_ids = {r["id"] for r in org.ok(org.get("admin", "/api/requisitions?scope=approve"))}
    assert approve_ids.isdisjoint({req1["id"], req2["id"]})
    manage = "/api/requisitions?scope=manage"
    assert org.get("lead_a", manage).status_code == 403
    managed = org.ok(org.get("admin", manage))
    assert {r["id"] for r in managed} == {req1["id"], req2["id"]}
    assert all(r["can_delete"] and not r["can_approve"] for r in managed)
    d1 = org.ok(org.get("admin", f"/api/requisitions/{req1['id']}"))
    assert d1["can_approve"] is False and d1["can_cancel"] is True
    assert org.post("admin", f"/api/requisitions/{req1['id']}/decide", {"approve": True}).status_code == 403
    org.ok(org.post("lead_a", f"/api/requisitions/{req1['id']}/decide", {"approve": True}))
    org.ok(org.post("admin", f"/api/requisitions/{req2['id']}/cancel"))
    assert org.ok(org.get("admin", f"/api/requisitions/{req2['id']}"))["status"] == "CANCELLED"
    assert org.ok(org.get("admin", manage)) == []

    # 2. 代签收（单行与整单）及代登记改归还日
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
    org.ok(org.post("lead_a", f"/api/requisitions/{req_b['id']}/decide", {"approve": True}))
    org.ok(org.post("admin", f"/api/requisitions/{req_b['id']}/issue-claim"))
    doc_b = erp_doc(org, "LL", [
        {"material_code": "M-CABLE", "qty": 5},
        {"material_code": "M-MPO", "qty": 2},
    ], remark=req_b["no"])
    bl1 = org.ok(org.post("admin", "/api/erp/bind", {
        "req_item_id": req_b["items"][0]["id"], "erp_line_id": doc_b["lines"][0]["id"], "expected_qty": doc_b["lines"][0]["qty"],
    }))
    bl2 = org.ok(org.post("admin", "/api/erp/bind", {
        "req_item_id": req_b["items"][1]["id"], "erp_line_id": doc_b["lines"][1]["id"], "expected_qty": doc_b["lines"][1]["qty"],
    }))
    assert org.ok(org.get("admin", f"/api/scan/{doc_b['no']}"))["to_sign"] == 2
    bres = org.ok(org.post("admin", "/api/lines/batch-sign", {
        "line_ids": [bl1["id"], bl2["id"]], "photos": [org.photo("admin")], "note": "管理员整单代签收",
    }))
    assert bres["signed"] == 2
    assert org.ok(org.get("admin", f"/api/lines/{bl1['id']}"))["signed"] is True

    # 管理员代登记改归还日，由持有人的直属上级审批。
    new_date = (clock.today() + timedelta(days=45)).isoformat()
    org.ok(org.post("admin", f"/api/lines/{line['id']}/due-change", {"new_date": new_date, "reason": "延期"}))
    assert org.ok(org.get("admin", "/api/line-requests")) == []
    lreqs = org.ok(org.get("lead_a", "/api/line-requests"))
    assert len(lreqs) == 1
    url = f"/api/line-requests/{lreqs[0]['id']}/decide"
    assert org.post("admin", url, {"approve": True}).status_code == 403
    org.ok(org.post("lead_a", url, {"approve": True}))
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
    a1_uid = ref.user("a1")

    async def _freeze_a1():
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_uid)).frozen = True
            await db.commit()

    asyncio.run(_freeze_a1())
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
    assert org.post("a1", "/api/returns/allocate", {"erp_doc_id": 1, "event_ids": [1]}).status_code == 403
    assert org.post("keeper", "/api/recon/close/2026-10").status_code == 403
    assert org.post("vp", "/api/recon/close/2026-10").status_code == 403

    ll = issue(org, ref, qty=5, sign=False)["_doc"]
    rec = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ll["no"])
    assert org.post("keeper", f"/api/recon/docs/{rec['id']}/close").status_code == 403
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 5}])
    assert org.post("fin", f"/api/erp/docs/{tl['id']}/receive").status_code == 403
    assert org.ok(org.post("keeper", f"/api/erp/docs/{tl['id']}/receive"))["received"] is True

    # 领料专员代签收仍被拒绝
    line = issue(org, ref, who="a1", sign=False)
    assert org.post("keeper", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("keeper")]}).status_code == 403


def test_admin_modify_disable_delete_other_accounts(org, ref):
    """系统管理员可修改、停用/启用、删除其他账户；不可停用/删除本人或取消本人管理员角色；已有业务记录的账号不可删除。"""
    from app.db.models import Delegate, Todo
    from app.platform.common import add_todo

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
    async def _add_todos_lead_b():
        async with dbmod.SessionLocal() as db:
            await add_todo(db, lead_b_id, "NOTICE", "测试通知", notice=True)
            await add_todo(db, admin_id, "OFFBOARD", "关于该用户的待办", "user", lead_b_id)
            await db.commit()

    asyncio.run(_add_todos_lead_b())
    assert org.ok(org.c.delete(f"/api/users/{lead_b_id}", headers=org._h("admin"))) == {"ok": True}
    assert org.c.get("/api/auth/me", headers={"Authorization": f"Bearer {lead_b_tok}"}).status_code == 401

    async def _check_deleted_lead_b():
        async with dbmod.SessionLocal() as db:
            assert await db.get(User, lead_b_id) is None
            assert (await db.get(User, b1_id)).manager_id is None
            assert await db.scalar(select(Todo.id).where(Todo.user_id == lead_b_id)) is None
            assert await db.scalar(select(Todo.id).where(Todo.ref_type == "user", Todo.ref_id == lead_b_id)) is None
            assert await db.scalar(select(Delegate.id).where(Delegate.principal_id == lead_b_id)) is None

    asyncio.run(_check_deleted_lead_b())

    # 可删除其他管理员账号，删除不存在账号返回 404
    assert org.ok(org.c.delete(f"/api/users/{admin2_id}", headers=org._h("admin"))) == {"ok": True}
    assert org.c.delete(f"/api/users/{admin2_id}", headers=org._h("admin")).status_code == 404


def test_admin_override_claimed_requisition_edit_delete_and_batch_delete(org, ref):
    """审核通过状态下：普通用户禁止直接修改、撤回或删除；系统管理员不可直接修改或撤回（需先释放接单并退单打回），
    但可直接删除与批量删除流程中任意状态的申请（含已审核通过、已接单与已开单）。"""
    req = make_req(org, ref, who="a1")
    rid = req["id"]
    org.ok(org.post("lead_a", f"/api/requisitions/{rid}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))

    # 已审核通过状态：普通申请人不可编辑/删除/撤回；系统管理员不可直接编辑/撤回，但可直接删除
    v_a1 = org.ok(org.get("a1", f"/api/requisitions/{rid}"))
    assert v_a1["passed_first_node"] is True
    assert v_a1["can_edit"] is False and v_a1["can_delete"] is False and v_a1["can_cancel"] is False
    v_adm = org.ok(org.get("admin", f"/api/requisitions/{rid}"))
    assert v_adm["passed_first_node"] is True
    assert v_adm["can_edit"] is False and v_adm["can_cancel"] is False and v_adm["can_delete"] is True

    edit_body = {
        "project_id": ref.project("PDJ001"),
        "reason_code": "R02",
        "remark": "退单后管理员修正并重提",
        "expected_return": (clock.today() + timedelta(days=20)).isoformat(),
        "items": [{"material_id": ref.material("M-CABLE"), "qty": 6}],
    }
    assert org.put("a1", f"/api/requisitions/{rid}", edit_body).status_code == 400
    assert org.put("admin", f"/api/requisitions/{rid}", edit_body).status_code == 400
    assert org.c.delete(f"/api/requisitions/{rid}", headers=org._h("a1")).status_code == 400
    assert org.post("admin", f"/api/requisitions/{rid}/cancel").status_code == 400

    # 系统管理员可释放他人接单锁并执行退单打回，打回后回到提交申请节点，可修改重提、撤回或删除
    released = org.ok(org.post("admin", f"/api/requisitions/{rid}/issue-release"))
    assert released["issue_claimed_by"] is None
    ret = org.ok(org.post("admin", f"/api/requisitions/{rid}/return", {"reason": "管理员退单修正"}))
    assert ret["status"] == "RETURNED" and ret["can_edit"] is True and ret["can_delete"] is True
    updated = org.ok(org.put("admin", f"/api/requisitions/{rid}", edit_body))
    assert updated["status"] == "PENDING" and updated["passed_first_node"] is True
    assert updated["can_cancel"] is True and updated["can_delete"] is True
    assert org.ok(org.post("admin", f"/api/requisitions/{rid}/cancel")) == {"ok": True}
    assert org.ok(org.c.delete(f"/api/requisitions/{rid}", headers=org._h("admin"))) == {"ok": True}

    # 批量删除：普通用户自动跳过已审核通过（未退单）的申请；系统管理员可直接删除全部勾选申请（含已审核通过）
    req2 = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{req2['id']}/decide", {"approve": True}))
    req_pen = make_req(org, ref, who="a1")
    req_ret = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{req_ret['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req_ret['id']}/return", {"reason": "退单待删"}))
    r_a1_batch = org.ok(org.post("a1", "/api/requisitions/batch-delete", {"ids": [req2["id"]]}))
    assert r_a1_batch["deleted"] == 0 and len(r_a1_batch["skipped"]) == 1
    assert "退单打回" in r_a1_batch["skipped"][0]["reason"]
    r_adm_batch = org.ok(org.post("admin", "/api/requisitions/batch-delete", {
        "ids": [req2["id"], req_pen["id"], req_ret["id"]],
    }))
    assert r_adm_batch["deleted"] == 3 and r_adm_batch["skipped"] == []
    assert org.get("admin", f"/api/requisitions/{req2['id']}").status_code == 404


def test_admin_proxy_requisition_and_delegate_for_others(org, ref):
    """系统管理员可代任意在职人员提交领料申请与设置代理审核；非管理员不可代他人设置代理。"""
    # 1. 管理员代 b1 提交领料申请
    proxy_req = make_req(org, ref, who="admin", user_id=ref.user("b1"), remark="管理员代提交")
    assert proxy_req["user_id"] == ref.user("b1") and proxy_req["created_by_id"] == ref.user("admin")
    b1_notices = [t["title"] for t in org.ok(org.get("b1", "/api/todos")) if t["is_notice"]]
    assert any(proxy_req["no"] in title for title in b1_notices)

    # 2. 管理员代 lead_a 设置 keeper 为代理审核人（跨同级/上级限制）
    span = {"start_at": "2026-11-01T00:00:00", "end_at": "2026-11-10T00:00:00"}
    assert org.post("a1", "/api/delegates", {
        "principal_id": ref.user("lead_a"), "agent_id": ref.user("lead_b"), **span,
    }).status_code == 403
    assert org.post("admin", "/api/delegates", {
        "principal_id": ref.user("lead_a"), "agent_id": ref.user("lead_a"), **span,
    }).status_code == 400

    d = org.ok(org.post("admin", "/api/delegates", {
        "principal_id": ref.user("lead_a"), "agent_id": ref.user("keeper"), **span,
    }))
    rows = org.ok(org.get("admin", "/api/delegates"))
    rec = next(x for x in rows if x["id"] == d["id"])
    assert rec["principal_id"] == ref.user("lead_a") and rec["agent_id"] == ref.user("keeper")
    assert any("代 组长甲" in t["title"] for t in org.ok(org.get("keeper", "/api/todos")) if t["is_notice"])
    assert any("为您设置代理审核人" in t["title"] for t in org.ok(org.get("lead_a", "/api/todos")) if t["is_notice"])

    # 代理生效：keeper 可以代理身份审核 a1 的申请
    req_a1 = make_req(org, ref, who="a1")
    decided = org.ok(org.post("keeper", f"/api/requisitions/{req_a1['id']}/decide", {"approve": True}))
    assert decided["status"] == "APPROVED" and decided["decided_as"] == "DELEGATE"


def test_admin_unlock_locked_line(org, ref):
    """系统管理员可解锁结存已恢复正常的锁定领用行；结存仍异常时拦截；非管理员无权解锁。"""
    from app.db.models import Event, LedgerLine, Todo

    line = issue(org, ref, who="a1", qty=10)
    org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {
        "qty": 6, "dest": "D02", "photos": [org.photo("a1")],
    }))
    # 模拟并发超扣导致巡检锁行（结存 -2）
    a1_id = ref.user("a1")

    async def _inject_bad_ev():
        async with dbmod.SessionLocal() as db:
            bad_ev = Event(
                line_id=line["id"], code=line["code"], etype="CONSUME", qty=6, dest="D02",
                operator_id=a1_id, holder_id=a1_id,
            )
            db.add(bad_ev)
            await db.commit()

    asyncio.run(_inject_bad_ev())
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))

    a1_detail = org.ok(org.get("a1", f"/api/lines/{line['id']}"))
    adm_detail = org.ok(org.get("admin", f"/api/lines/{line['id']}"))
    assert a1_detail["locked"] is True and a1_detail["actions"]["unlock"] is False
    assert adm_detail["locked"] is True and adm_detail["actions"]["unlock"] is True
    assert adm_detail["lock_reason"] and "-2" in adm_detail["lock_reason"]

    # 非管理员无权解锁；结存仍异常时管理员也不能盲解
    assert org.post("a1", f"/api/lines/{line['id']}/unlock", {"reason": "尝试越权"}).status_code == 403
    assert org.post("keeper", f"/api/lines/{line['id']}/unlock", {"reason": "尝试越权"}).status_code == 403
    r_bad = org.post("admin", f"/api/lines/{line['id']}/unlock", {"reason": "强解"})
    assert r_bad.status_code == 400 and "仍异常" in r_bad.json()["detail"]

    # 模拟异常锁定行结存已正常（例如运维修复或人工锁定），管理员填原因解锁
    line2 = issue(org, ref, who="a1", qty=10)
    admin_uid = ref.user("admin")

    async def _manual_lock():
        async with dbmod.SessionLocal() as db:
            ln2 = await db.get(LedgerLine, line2["id"])
            ln2.locked = True
            ln2.lock_reason = "人工排查暂锁"
            db.add(Todo(user_id=admin_uid, kind="LOCKED_LINE", title=f"锁行：{ln2.code}",
                        ref_type="line", ref_id=ln2.id))
            await db.commit()

    asyncio.run(_manual_lock())

    assert org.post("admin", f"/api/lines/{line2['id']}/unlock", {"reason": "   "}).status_code == 400
    unlocked = org.ok(org.post("admin", f"/api/lines/{line2['id']}/unlock", {"reason": "已核查结存无误"}))
    assert unlocked["locked"] is False and unlocked["lock_reason"] is None
    assert unlocked["actions"]["unlock"] is False
    assert any(e["etype"] == "UNLOCK" and e["etype_name"] == "管理员解锁" for e in unlocked["events"])
    assert not any(t["kind"] == "LOCKED_LINE" and t["ref_id"] == line2["id"]
                   for t in org.ok(org.get("admin", "/api/todos")))
    assert any("已解锁领用行" in t["title"] for t in org.ok(org.get("a1", "/api/todos")) if t["is_notice"])
    # 解锁后可正常继续操作
    org.ok(org.post("a1", f"/api/lines/{line2['id']}/consume", {
        "qty": 2, "dest": "D02", "photos": [org.photo("a1")],
    }))


def test_admin_global_todos_read_and_force_close(org, ref, monkeypatch):
    """系统管理员可查看全员/指定人员待办、将他人通知标为已读并强制关闭任意待办（含企微待办销项状态）；非管理员仍受限。"""
    from app.core.config import settings
    from app.db.models import Todo

    req = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))

    # 非管理员不可看全员/他人待办
    assert org.get("a1", "/api/todos?scope=all").status_code == 403
    assert org.get("lead_a", f"/api/todos?user_id={ref.user('keeper')}").status_code == 403

    # 管理员可看全员待办并按人员筛选，返回 user_id 与 user_name
    all_todos = org.ok(org.get("admin", "/api/todos?scope=all"))
    assert any(t["user_id"] == ref.user("keeper") and t["kind"] == "ISSUE" and t["user_name"] == "领料对账员" for t in all_todos)
    assert any(t["user_id"] == ref.user("a1") and t["is_notice"] and t["user_name"] == "组员甲一" for t in all_todos)
    only_keeper = org.ok(org.get("admin", f"/api/todos?scope=all&user_id={ref.user('keeper')}"))
    assert only_keeper and all(t["user_id"] == ref.user("keeper") for t in only_keeper)

    a1_notice = next(t for t in all_todos if t["user_id"] == ref.user("a1") and t["is_notice"])
    keeper_issue = next(t for t in all_todos if t["user_id"] == ref.user("keeper") and t["kind"] == "ISSUE")

    # 非管理员不可操作他人通知或强制关闭待办
    assert org.post("b1", f"/api/todos/{a1_notice['id']}/read").status_code == 403
    assert org.post("keeper", f"/api/todos/{keeper_issue['id']}/close").status_code == 403

    # 管理员可将他人通知标为已读
    assert org.ok(org.post("admin", f"/api/todos/{a1_notice['id']}/read")) == {"ok": True}
    assert all(t["id"] != a1_notice["id"] for t in org.ok(org.get("a1", "/api/todos")))

    # 管理员可强制关闭任意待办，已绑定企微原生待办时自动置为 CLOSING 以便后台销项
    monkeypatch.setattr(settings, "wecom_corp_id", "ww_test")
    monkeypatch.setattr(settings, "wecom_agent_id", 1000001)
    monkeypatch.setattr(settings, "wecom_secret", "sec_test")
    async def _mark_wx_todo():
        async with dbmod.SessionLocal() as db:
            t_row = await db.get(Todo, keeper_issue["id"])
            t_row.wecom_todo_id = "wx_todo_force_close_1"
            t_row.wecom_todo_state = "OPEN"
            await db.commit()

    asyncio.run(_mark_wx_todo())
    assert org.ok(org.post("admin", f"/api/todos/{keeper_issue['id']}/close")) == {"ok": True}

    async def _check_wx_todo():
        async with dbmod.SessionLocal() as db:
            t_row = await db.get(Todo, keeper_issue["id"])
            assert t_row.state == "DONE"
            assert t_row.wecom_todo_state == "CLOSING"

    asyncio.run(_check_wx_todo())

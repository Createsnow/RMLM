"""按岗定责权限体系（四大业务角色 + 系统管理员、RMLM_STRICT_SOD 内控开关）与领料退单/接单/撤绑/角色迁移测试。"""
import asyncio
from datetime import timedelta

from sqlalchemy import select

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.main import init_db
from app.db.models import SysSetting, Todo, User
from app.core.security import hash_password
from app.platform.policies import ROLE_PERMS

from .conftest import PW
from .helpers import erp_doc, issue, make_req


def _add_user(username: str, name: str, roles: str, manager_id: int | None = None) -> int:
    async def _run():
        async with dbmod.SessionLocal() as db:
            u = User(
                username=username,
                name=name,
                roles=roles,
                manager_id=manager_id,
                password_hash=hash_password(PW),
            )
            db.add(u)
            await db.commit()
            return u.id

    return asyncio.run(_run())


def test_rbac_roles_and_atomic_permissions(org, ref):
    """验证 /api/roles、/api/permissions、user.perms 以及四大业务角色（申请人/审核人/领料对账员/关账复核员）权限边界。"""
    roles = {r["code"]: r for r in org.ok(org.get("admin", "/api/roles"))}
    assert set(roles) == {"USER", "APPROVER", "KEEPER", "FINANCE", "ADMIN"}
    assert roles["USER"]["name"] == "申请人"
    assert roles["APPROVER"]["name"] == "审核人"
    assert roles["KEEPER"]["name"] == "领料对账员"
    assert roles["FINANCE"]["name"] == "关账复核员"
    assert roles["ADMIN"]["name"] == "系统管理员"
    assert not ({"RECON", "MANAGER", "WAREHOUSE", "DEPT_HEAD", "VP", "PROJECT_VIEW"} & set(roles))

    assert "dict:approve" in roles["APPROVER"]["perms"] and "req:approve" in roles["APPROVER"]["perms"]
    assert "sys:users" not in roles["APPROVER"]["perms"] and "recon:close" not in roles["APPROVER"]["perms"]
    assert {"issue:return_req", "wh:receive", "wh:location", "recon:view", "recon:run", "recon:confirm"} <= set(roles["KEEPER"]["perms"])
    assert "recon:view_all" not in roles["KEEPER"]["perms"] and "recon:close" not in roles["KEEPER"]["perms"]
    assert {"recon:view", "recon:view_all", "recon:run", "recon:close"} <= set(roles["FINANCE"]["perms"])
    assert "issue:bind" not in roles["FINANCE"]["perms"] and "wh:receive" not in roles["FINANCE"]["perms"]

    perms_catalog = {p["code"] for p in org.ok(org.get("admin", "/api/permissions"))}
    assert {"issue:claim", "issue:return_req", "issue:unbind", "recon:confirm", "recon:view_all", "recon:close", "req:approve"} <= perms_catalog

    _add_user("k_only", "专职领料对账员", "USER,KEEPER", ref.user("head"))
    _add_user("ap_only", "专职审核人", "USER,APPROVER")

    me_k = org.ok(org.get("k_only", "/api/auth/me"))
    assert "issue:bind" in me_k["perms"] and "recon:confirm" in me_k["perms"] and "recon:close" not in me_k["perms"]

    # 1. 审核人（无下属）收到待审核待办，可审核他人申请及本人申请（decided_as=ROLE）
    req = make_req(org, ref, who="a1")
    ap_todos = [t for t in org.ok(org.get("ap_only", "/api/todos")) if t["kind"] == "APPROVE" and t["ref_id"] == req["id"]]
    assert len(ap_todos) == 1
    assert any(r["id"] == req["id"] for r in org.ok(org.get("ap_only", "/api/requisitions?scope=approve")))
    decided = org.ok(org.post("ap_only", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert decided["status"] == "APPROVED" and decided["decided_as"] == "ROLE"

    own_req = make_req(org, ref, who="ap_only")
    own_todos = [t for t in org.ok(org.get("ap_only", "/api/todos")) if t["kind"] == "APPROVE" and t["ref_id"] == own_req["id"]]
    assert len(own_todos) == 1
    approve_list = org.ok(org.get("ap_only", "/api/requisitions?scope=approve"))
    own_row = next((r for r in approve_list if r["id"] == own_req["id"]), None)
    assert own_row is not None and own_row["can_approve"] is True
    assert org.ok(org.get("ap_only", f"/api/requisitions/{own_req['id']}"))["can_approve"] is True
    own_decided = org.ok(org.post("ap_only", f"/api/requisitions/{own_req['id']}/decide", {"approve": True}))
    assert own_decided["status"] == "APPROVED" and own_decided["decided_as"] == "ROLE"
    assert not any(
        t["kind"] == "APPROVE" and t["ref_id"] == own_req["id"]
        for t in org.ok(org.get("ap_only", "/api/todos"))
    )

    # 非审核人岗（即使是直属上级）仍不可自审本人申请
    lead_own_req = make_req(org, ref, who="lead_a")
    assert all(r["id"] != lead_own_req["id"] for r in org.ok(org.get("lead_a", "/api/requisitions?scope=approve")))
    assert org.ok(org.get("lead_a", f"/api/requisitions/{lead_own_req['id']}"))["can_approve"] is False
    assert org.post("lead_a", f"/api/requisitions/{lead_own_req['id']}/decide", {"approve": True}).status_code == 403

    # 2. 领料对账员可开单绑定、实物收货确认、对账确认、发起冲销与双轨抽查，但不能关账
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"], who="k_only")
    assert org.get("k_only", "/api/requisitions?scope=issue").status_code == 200
    org.ok(org.post("k_only", f"/api/requisitions/{req['id']}/issue-claim"))
    line = org.ok(org.post("k_only", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
    }))
    org.ok(org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("a1")]}))
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {
        "qty": 2, "dest": "D01", "ship_no": "XSCK-1", "photos": [org.photo("a1")],
    }))
    ev = [e for e in out["events"] if e["etype"] == "CONSUME"][0]

    org.ok(org.post("k_only", "/api/recon/run"))
    k_docs = org.ok(org.get("k_only", "/api/recon/docs"))
    rec = next(d for d in k_docs if d["erp_doc_no"] == doc["no"])
    org.ok(org.post("k_only", f"/api/recon/docs/{rec['id']}/confirm"))
    assert org.post("k_only", f"/api/recon/docs/{rec['id']}/close").status_code == 403
    rev = org.ok(org.post("k_only", "/api/reversals", {"event_id": ev["id"], "reason": "领料对账员发起冲销"}))
    assert rev["status"] == "PENDING"
    par = org.ok(org.post("k_only", "/api/parallel/sample"))
    assert len(par["rows"]) >= 1

    tl_recv_doc = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2}], who="k_only")
    assert org.post("fin", f"/api/erp/docs/{tl_recv_doc['id']}/receive").status_code == 403
    assert org.ok(org.post("k_only", f"/api/erp/docs/{tl_recv_doc['id']}/receive"))["received"] is True

    # 3. 关账复核员（财务）可查看全量单据并决定关账，但不能出库绑定或改主档
    assert org.get("fin", "/api/requisitions?scope=issue").status_code == 403
    assert org.post("fin", "/api/projects", {"code": "P-NO", "name": "无权新建"}).status_code == 403
    org.ok(org.post("fin", f"/api/recon/docs/{rec['id']}/close"))

    # 4. 审核人可审核他人及本人的续期/改归还日，以及解冻账号
    new_due = (clock.today() + timedelta(days=40)).isoformat()
    org.ok(org.post("a1", f"/api/lines/{line['id']}/due-change", {"new_date": new_due, "reason": "项目延期"}))
    lreqs = org.ok(org.get("ap_only", "/api/line-requests"))
    assert any(x["line_id"] == line["id"] for x in lreqs)
    org.ok(org.post("ap_only", f"/api/line-requests/{lreqs[0]['id']}/decide", {"approve": True}))

    # 审核人本人名下领用行提交改归还日：本人收到待办、出现在 /api/line-requests 并可直接自审
    own_doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=own_req["no"], who="k_only")
    org.ok(org.post("k_only", f"/api/requisitions/{own_req['id']}/issue-claim"))
    own_line = org.ok(org.post("k_only", "/api/erp/bind", {
        "req_item_id": own_req["items"][0]["id"], "erp_line_id": own_doc["lines"][0]["id"],
    }))
    org.ok(org.post("ap_only", f"/api/lines/{own_line['id']}/sign", {"photos": [org.photo("ap_only")]}))
    own_new_due = (clock.today() + timedelta(days=45)).isoformat()
    org.ok(org.post("ap_only", f"/api/lines/{own_line['id']}/due-change", {"new_date": own_new_due, "reason": "自审延期"}))
    own_lreqs = org.ok(org.get("ap_only", "/api/line-requests"))
    own_lr = next((x for x in own_lreqs if x["line_id"] == own_line["id"]), None)
    assert own_lr is not None
    assert any(
        t["kind"] == "LINE_APPROVE" and t["ref_id"] == own_lr["id"]
        for t in org.ok(org.get("ap_only", "/api/todos"))
    )
    org.ok(org.post("ap_only", f"/api/line-requests/{own_lr['id']}/decide", {"approve": True}))
    assert org.ok(org.get("ap_only", f"/api/lines/{own_line['id']}"))["due_date"] == own_new_due
    assert not any(
        t["kind"] == "LINE_APPROVE" and t["ref_id"] == own_lr["id"]
        for t in org.ok(org.get("ap_only", "/api/todos"))
    )

    a1_uid = ref.user("a1")

    async def _freeze():
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_uid)).frozen = True
            await db.commit()

    asyncio.run(_freeze())
    assert org.ok(org.post("ap_only", f"/api/users/{ref.user('a1')}/unfreeze"))["frozen"] is False


def _review_todos(org, who, rev_id):
    return [t for t in org.ok(org.get(who, "/api/todos"))
            if t["kind"] == "REVERSAL_REVIEW" and t["ref_id"] == rev_id]


def test_reversal_uses_close_permission_for_request_review_and_todos(org, ref, monkeypatch):
    """报废退库误登：只持有关账复核权限就能发起、查看及复核，不能处理本人申请。"""
    line = issue(org, ref, qty=35)
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/scrap", {
        "mode": "WHOLE", "qty": 35, "reason": "F01", "photos": [org.photo("a1")],
    }))
    ev = next(e for e in out["events"] if e["etype"] == "SCRAP")
    body = {"event_id": ev["id"], "reason": "日期填写错误"}
    # 临时给非财务岗位仅分配关账复核权限，验证流程没有写死岗位或要求额外的冲销权限。
    monkeypatch.setitem(ROLE_PERMS, "APPROVER", frozenset({"recon:close"}))
    _add_user("dual", "兼岗复核员", "USER,ADMIN,FINANCE")
    assert org.ok(org.get("head", f"/api/lines/{line['id']}"))["actions"]["reversal"] is True
    rev = org.ok(org.post("head", "/api/reversals", body))
    url = f"/api/reversals/{rev['id']}/decide"
    assert not _review_todos(org, "head", rev["id"])
    assert not _review_todos(org, "keeper", rev["id"])
    for who in ("fin", "admin", "dual", "vp"):
        assert len(_review_todos(org, who, rev["id"])) == 1
    for who in ("head", "keeper"):
        assert org.ok(org.get(who, "/api/reversals"))[0]["can_review"] is False
        for decision in (True, False):
            assert org.post(who, url, {"approve": decision}).status_code == 403
    assert org.ok(org.get("fin", "/api/reversals"))[0]["can_review"] is True
    assert org.ok(org.post("fin", url, {"approve": False}))["status"] == "REJECTED"
    assert not _review_todos(org, "dual", rev["id"])
    assert org.post("admin", url, {"approve": True}).status_code == 400

    rev = org.ok(org.post("fin", "/api/reversals", body))
    url = f"/api/reversals/{rev['id']}/decide"
    assert org.post("fin", url, {"approve": True}).status_code == 403
    assert org.ok(org.post("head", url, {"approve": True}))["status"] == "EFFECTIVE"
    assert org.ok(org.get("a1", f"/api/lines/{line['id']}"))["balance"] == "35"
    assert not _review_todos(org, "admin", rev["id"])


def test_existing_pending_reversal_gets_missing_reviewers_once(org, ref):
    """旧版仅给管理员派单。升级补派给关账复核员，保留已有待办和原截止时间。"""
    line = issue(org, ref)
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {
        "qty": 2, "dest": "D01", "ship_no": "XSCK-MIGRATE", "photos": [org.photo("a1")],
    }))
    ev = next(e for e in out["events"] if e["etype"] == "CONSUME")
    rev = org.ok(org.post("keeper", "/api/reversals", {"event_id": ev["id"], "reason": "误登"}))
    old = _review_todos(org, "admin", rev["id"])[0]
    missing = _review_todos(org, "fin", rev["id"])[0]

    async def _upgrade():
        async with dbmod.SessionLocal() as db:
            await db.delete(await db.get(Todo, missing["id"]))
            await db.delete(await db.get(SysSetting, "migrated_reversal_close_perm_v1"))
            await db.commit()
        clock.set_now(clock.now() + timedelta(hours=3))
        await init_db()
        await init_db()

    asyncio.run(_upgrade())
    assert _review_todos(org, "admin", rev["id"]) == [old]
    tasks = _review_todos(org, "fin", rev["id"])
    assert len(tasks) == 1 and tasks[0]["due_at"] == old["due_at"]
    org.ok(org.post("fin", f"/api/reversals/{rev['id']}/decide", {"approve": True}))
    assert not _review_todos(org, "admin", rev["id"])


def test_strict_sod_enforces_separation_even_for_admin(org, ref, monkeypatch):
    """开启 RMLM_STRICT_SOD=1 后，冲销复核仍严格职责分离（管理员不可自发自复）；
    但审核人权限（APPROVER / ADMIN）始终允许在「待我审核」看到并审核本人领料申请与延期（不受 RMLM_STRICT_SOD 限制）。"""
    monkeypatch.setattr(settings, "strict_sod", True)
    me = org.ok(org.get("admin", "/api/auth/me"))
    assert me["strict_sod"] is True
    _add_user("ap_strict", "严格模式下审核人", "USER,APPROVER", ref.user("head"))

    # 1. 即使开启 RMLM_STRICT_SOD=1，具备审核人权限的账号（APPROVER 与 ADMIN）提交本人申请后均会进入「待我审核」并收到待办，可直接自审
    req_ap = make_req(org, ref, who="ap_strict")
    assert any(r["id"] == req_ap["id"] for r in org.ok(org.get("ap_strict", "/api/requisitions?scope=approve")))
    assert any(
        t["kind"] == "APPROVE" and t["ref_id"] == req_ap["id"]
        for t in org.ok(org.get("ap_strict", "/api/todos"))
    )
    assert org.ok(org.get("ap_strict", f"/api/requisitions/{req_ap['id']}"))["can_approve"] is True
    dec_ap = org.ok(org.post("ap_strict", f"/api/requisitions/{req_ap['id']}/decide", {"approve": True}))
    assert dec_ap["status"] == "APPROVED" and dec_ap["decided_as"] == "ROLE"

    req = make_req(org, ref, who="admin")
    assert any(r["id"] == req["id"] for r in org.ok(org.get("admin", "/api/requisitions?scope=approve")))
    assert any(
        t["kind"] == "APPROVE" and t["ref_id"] == req["id"]
        for t in org.ok(org.get("admin", "/api/todos"))
    )
    assert org.ok(org.get("admin", f"/api/requisitions/{req['id']}"))["can_approve"] is True
    dec_adm = org.ok(org.post("admin", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert dec_adm["status"] == "APPROVED" and dec_adm["decided_as"] == "ADMIN"

    # 仅靠直属上级身份（无 APPROVER 角色）提交本人申请仍不可自审
    req_lead = make_req(org, ref, who="lead_a")
    assert all(r["id"] != req_lead["id"] for r in org.ok(org.get("lead_a", "/api/requisitions?scope=approve")))
    assert org.post("lead_a", f"/api/requisitions/{req_lead['id']}/decide", {"approve": True}).status_code == 403

    # 2. 管理员发起冲销后不可自己复核，须由另一位有关账复核权限的人员复核
    line = issue(org, ref, who="a1")
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {
        "qty": 2, "dest": "D01", "ship_no": "XSCK-SOD", "photos": [org.photo("a1")],
    }))
    ev = [e for e in out["events"] if e["etype"] == "CONSUME"][0]
    rev = org.ok(org.post("admin", "/api/reversals", {"event_id": ev["id"], "reason": "管理员发起"}))
    assert org.post("admin", f"/api/reversals/{rev['id']}/decide", {"approve": True}).status_code == 403
    org.ok(org.post("admin2", f"/api/reversals/{rev['id']}/decide", {"approve": True}))


def test_solo_approver_fallback_to_self_even_in_strict_sod(api, monkeypatch):
    """仅存在单个审核人账号（无上级且无其他审核人/管理员）时，即使开启 RMLM_STRICT_SOD=1 也可正常提交并在「待我审核」自审。"""
    from sqlalchemy import text
    from app.db.models import Material, Project

    monkeypatch.setattr(settings, "strict_sod", True)

    async def _seed_solo_approver():
        async with dbmod.SessionLocal() as db:
            await db.execute(text("DELETE FROM users"))
            db.add(User(
                username="solo_ap",
                name="唯一审核人",
                roles="USER,APPROVER",
                password_hash=hash_password(PW),
            ))
            p = Project(code="PDJ-SOLO-AP", name="单审核人项目")
            m = Material(code="M-SOLO-AP", name="单审核人料", spec="1m", unit="米", unit_price=10)
            db.add_all([p, m])
            await db.commit()
            return p.id, m.id

    pid, mid = asyncio.run(_seed_solo_approver())
    req = api.ok(api.post("solo_ap", "/api/requisitions", {
        "project_id": pid,
        "reason_code": "R01",
        "remark": "唯一审核人自提自审",
        "expected_return": (clock.today() + timedelta(days=10)).isoformat(),
        "items": [{"material_id": mid, "qty": 5}],
    }))
    assert req["approver"] == "唯一审核人"
    assert any(r["id"] == req["id"] for r in api.ok(api.get("solo_ap", "/api/requisitions?scope=approve")))
    assert any(
        t["kind"] == "APPROVE" and t["ref_id"] == req["id"]
        for t in api.ok(api.get("solo_ap", "/api/todos"))
    )
    decided = api.ok(api.post("solo_ap", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert decided["status"] == "APPROVED" and decided["decided_as"] == "ROLE"


def test_keeper_issue_claim_lock_return_and_history_logs(org, ref):
    """领料对账员接单锁定（防多专员撞单与在途改删）→ 释放 → 退单打回 → 申请人修改重提，全程流转日志留痕。"""
    _add_user("keeper2", "领料对账员二", "USER,KEEPER", ref.user("head"))

    req = make_req(org, ref, who="a1")
    rid = req["id"]
    org.ok(org.post("lead_a", f"/api/requisitions/{rid}/decide", {"approve": True, "note": "同意按需领用"}))

    # 1. 未接单前（含管理员）禁止手工绑定；keeper 接单锁定后，其他对账员与未接管的管理员均不可绑定
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"])
    bind_body = {"req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"]}
    assert org.ok(org.get("keeper", f"/api/requisitions/{rid}"))["can_bind_issue"] is False
    assert org.ok(org.get("admin", f"/api/requisitions/{rid}"))["can_bind_issue"] is False
    for who in ("keeper", "admin"):
        r_un = org.post(who, "/api/erp/bind", bind_body)
        assert r_un.status_code == 400 and "先接单" in r_un.json()["detail"]

    claimed = org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))
    assert claimed["issue_claimed_by"] == "领料对账员"
    assert claimed["can_release_issue"] is True
    assert claimed["can_bind_issue"] is True
    assert org.ok(org.get("admin", f"/api/requisitions/{rid}"))["can_bind_issue"] is False

    # 接单期间：其他领料对账员不可抢单、不可绑单、不可退单；管理员未接管也不可直接绑单；申请人不可修改/删除
    assert org.post("keeper2", f"/api/requisitions/{rid}/issue-claim").status_code == 400
    assert org.post("keeper2", f"/api/requisitions/{rid}/return", {"reason": "抢退"}).status_code == 400
    assert org.post("keeper2", "/api/erp/bind", bind_body).status_code == 400
    r_adm = org.post("admin", "/api/erp/bind", bind_body)
    assert r_adm.status_code == 400 and "接管" in r_adm.json()["detail"]

    a1_view = org.ok(org.get("a1", f"/api/requisitions/{rid}"))
    assert a1_view["can_edit"] is False and a1_view["can_delete"] is False
    assert org.put("a1", f"/api/requisitions/{rid}", {
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "试图在途修改",
        "expected_return": (clock.today() + timedelta(days=20)).isoformat(),
        "items": [{"material_id": ref.material("M-CABLE"), "qty": 5}],
    }).status_code == 400
    assert org.c.delete(f"/api/requisitions/{rid}", headers=org._h("a1")).status_code == 400
    assert org.post("keeper2", f"/api/requisitions/{rid}/issue-release").status_code == 403

    # 2. keeper 释放接单后，因申请已通过首个审核节点，申请人仍不可直接修改/删除/撤回；需由 keeper2 接单并退单打回申请人
    released = org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-release"))
    assert released["issue_claimed_by"] is None
    a1_after_release = org.ok(org.get("a1", f"/api/requisitions/{rid}"))
    assert a1_after_release["can_edit"] is False and a1_after_release["can_delete"] is False and a1_after_release["can_cancel"] is False

    org.ok(org.post("keeper2", f"/api/requisitions/{rid}/issue-claim"))
    assert org.post("keeper2", f"/api/requisitions/{rid}/return", {"reason": "  "}).status_code == 400
    ret = org.ok(org.post("keeper2", f"/api/requisitions/{rid}/return", {"reason": "仓库无库存，请改选替代料"}))
    assert ret["status"] == "RETURNED"
    assert ret["returned_by"] == "领料对账员二" and "无库存" in ret["return_note"]
    assert ret["issue_claimed_by"] is None
    assert org.ok(org.get("a1", f"/api/requisitions/{rid}"))["can_edit"] is True
    assert org.ok(org.get("a1", f"/api/requisitions/{rid}"))["can_delete"] is True

    # 退单后待开单待办关闭，ERP 单不能绑定，申请人收到通知
    async def _check_no_issue_todo():
        async with dbmod.SessionLocal() as db:
            assert await db.scalar(select(Todo.id).where(
                Todo.ref_type == "req", Todo.ref_id == rid, Todo.kind == "ISSUE", Todo.state == "OPEN"
            )) is None

    asyncio.run(_check_no_issue_todo())
    assert org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
    }).status_code == 400
    a1_notices = [t["title"] for t in org.ok(org.get("a1", "/api/todos")) if t["is_notice"]]
    assert any("退单" in title and req["no"] in title for title in a1_notices)

    # 3. 申请人基于退单申请修改并重提，状态回到 PENDING 且完整流转历史保留
    resub = org.ok(org.put("a1", f"/api/requisitions/{rid}", {
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "已改选替代料 MPO",
        "expected_return": (clock.today() + timedelta(days=25)).isoformat(),
        "items": [{"material_id": ref.material("M-MPO"), "qty": 3}],
    }))
    assert resub["status"] == "PENDING" and resub["return_note"] is None
    actions = [lg["action"] for lg in resub["logs"]]
    assert actions == ["CREATE", "APPROVE", "ISSUE_CLAIM", "ISSUE_RELEASE", "ISSUE_CLAIM", "RETURN", "RESUBMIT"]
    assert "仓库无库存" in resub["logs"][-2]["note"]
    assert "已退单" in resub["logs"][-1]["note"] and "仓库无库存" in resub["logs"][-1]["note"]


def test_keeper_unbind_unsigned_line_and_blocks_signed(org, ref):
    """未签收错绑允许领料对账员撤销绑定并恢复待开单；已签收领用行禁止撤绑。"""
    req = make_req(org, ref, who="a1", qty=10)
    rid = req["id"]
    org.ok(org.post("lead_a", f"/api/requisitions/{rid}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"])
    line = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
    }))

    req_d = org.ok(org.get("keeper", f"/api/requisitions/{rid}"))
    assert req_d["items"][0]["lines"][0]["can_unbind"] is True
    assert org.post("a1", f"/api/erp/unbind/{line['id']}", {"reason": "无权"}).status_code == 403

    res = org.ok(org.post("keeper", f"/api/erp/unbind/{line['id']}", {"reason": "错绑单据行"}))
    assert res["ok"] is True and res["line_code"] == line["code"]
    assert org.get("keeper", f"/api/lines/{line['id']}").status_code == 404

    req_after = org.ok(org.get("keeper", f"/api/requisitions/{rid}"))
    assert req_after["has_lines"] is False
    assert [lg["action"] for lg in req_after["logs"]][-2:] == ["BIND", "UNBIND"]

    async def _check_has_issue_todo():
        async with dbmod.SessionLocal() as db:
            assert await db.scalar(select(Todo.id).where(
                Todo.ref_type == "req", Todo.ref_id == rid, Todo.kind == "ISSUE", Todo.state == "OPEN"
            )) is not None

    asyncio.run(_check_has_issue_todo())

    line2 = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
    }))
    org.ok(org.post("a1", f"/api/lines/{line2['id']}/sign", {"photos": [org.photo("a1")]}))
    r_signed = org.post("keeper", f"/api/erp/unbind/{line2['id']}", {"reason": "已签收试图撤绑"})
    assert r_signed.status_code == 400 and "已签收" in r_signed.json()["detail"]


def test_init_db_one_time_role_reorg_v2_migration(org):
    """一次性升级迁移：存量 RECON/WAREHOUSE 合并至 KEEPER，MANAGER/VP/DEPT_HEAD 合并至 APPROVER，清理废弃角色且不回写手工调整。"""
    u_recon = _add_user("legacy_recon", "存量对账专员", "USER,RECON")
    u_wh = _add_user("legacy_wh", "存量仓管", "USER,WAREHOUSE")
    u_mgr = _add_user("legacy_mgr", "存量管理员", "USER,MANAGER")
    u_vp = _add_user("legacy_vp", "存量副总", "USER,VP")
    u_head = _add_user("legacy_head", "存量部门负责人", "USER,DEPT_HEAD")
    u_pm = _add_user("legacy_pm", "存量项目视图", "USER,PROJECT_VIEW")

    async def _run():
        async with dbmod.SessionLocal() as db:
            flag = await db.get(SysSetting, "migrated_role_reorg_v2")
            if flag:
                await db.delete(flag)
                await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, u_recon)).role_set == {"USER", "KEEPER"}
            assert (await db.get(User, u_wh)).role_set == {"USER", "KEEPER"}
            assert (await db.get(User, u_mgr)).role_set == {"USER", "APPROVER"}
            assert (await db.get(User, u_vp)).role_set == {"USER", "APPROVER"}
            assert (await db.get(User, u_head)).role_set == {"USER", "APPROVER"}
            assert (await db.get(User, u_pm)).role_set == {"USER"}
            # 迁移标记生效后再次启动不覆盖管理员后续手工调整
            (await db.get(User, u_mgr)).roles = "USER"
            await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, u_mgr)).role_set == {"USER"}

    asyncio.run(_run())


def test_top_level_manager_approval_fallback_skips_subordinate(org, ref):
    """顶层审核人（无直属上级）提交申请时，兜底路由不能落给自己的下属（即使下属也是 APPROVER）。"""
    req = make_req(org, ref, who="vp")
    assert req["approver"] != "负责人"
    assert req["approver"] in ("管理员", "管理员二")


def test_issue_claim_plan_b_todos_idempotent_and_self_combo_workflow(org, ref):
    """方案B验证：接单后关闭其他专员重复待办、同人重复接单幂等、未签收撤绑仅推接单人、释放后恢复全体待办；
    同时验证兼具 申请人+领料对账员+关账复核员 角色时，未被他人锁定时可全程自接单/自绑单/签收/对账/关账。"""
    keeper_uid = ref.user("keeper")
    keeper2_uid = _add_user("keeper2_b", "领料对账员B", "USER,KEEPER", ref.user("head"))
    combo_uid = _add_user("combo_ukf", "全岗经办人", "USER,KEEPER,FINANCE", ref.user("lead_a"))

    req = make_req(org, ref, who="combo_ukf", qty=10)
    rid = req["id"]
    org.ok(org.post("lead_a", f"/api/requisitions/{rid}/decide", {"approve": True}))

    async def _open_issue_user_ids():
        async with dbmod.SessionLocal() as db:
            rows = (await db.scalars(select(Todo.user_id).where(
                Todo.ref_type == "req", Todo.ref_id == rid, Todo.kind == "ISSUE", Todo.state == "OPEN"
            ))).all()
            return list(rows)

    # 1. 审核通过后，所有领料对账员均收到待开单待办
    open_before = set(asyncio.run(_open_issue_user_ids()))
    assert {keeper_uid, keeper2_uid, combo_uid} <= open_before

    # 2. keeper 接单后，仅保留 keeper 的待开单待办，其他专员（含 combo_ukf）待办自动关闭
    org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))
    assert asyncio.run(_open_issue_user_ids()) == [keeper_uid]

    # 3. 同一接单人双击重复接单幂等，不产生重复 ISSUE_CLAIM 日志
    org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))
    detail_after_dup = org.ok(org.get("keeper", f"/api/requisitions/{rid}"))
    assert [lg["action"] for lg in detail_after_dup["logs"]].count("ISSUE_CLAIM") == 1

    # 4. 他人抢单或直接绑单均被拒，并明确提示联系当前接单人释放接单
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"])
    bind_body = {"req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"]}
    r_claim = org.post("combo_ukf", f"/api/requisitions/{rid}/issue-claim")
    assert r_claim.status_code == 400 and "释放接单" in r_claim.json()["detail"]
    r_bind = org.post("combo_ukf", "/api/erp/bind", bind_body)
    assert r_bind.status_code == 400 and "释放接单" in r_bind.json()["detail"]

    # 5. 接单人绑定后撤绑未签收行，只补发接单人自己的待办，不惊动其他专员
    tmp_line = org.ok(org.post("keeper", "/api/erp/bind", bind_body))
    assert asyncio.run(_open_issue_user_ids()) == []
    org.ok(org.post("keeper", f"/api/erp/unbind/{tmp_line['id']}", {"reason": "先撤回重选"}))
    assert asyncio.run(_open_issue_user_ids()) == [keeper_uid]

    # 6. keeper 释放接单后，全体领料对账员重新收到待开单待办（且 keeper 自身不重复）
    org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-release"))
    open_after_release = asyncio.run(_open_issue_user_ids())
    assert {keeper_uid, keeper2_uid, combo_uid} <= set(open_after_release)
    assert open_after_release.count(keeper_uid) == 1

    # 7. 原申请人 combo_ukf（申请人+领料对账员+关账复核员）可自行接单、绑单、签收、消耗、对账确认与关账
    claimed_self = org.ok(org.post("combo_ukf", f"/api/requisitions/{rid}/issue-claim"))
    assert claimed_self["can_bind_issue"] is True
    assert asyncio.run(_open_issue_user_ids()) == [combo_uid]

    line = org.ok(org.post("combo_ukf", "/api/erp/bind", bind_body))
    assert "自领自开" in line["flags"]
    org.ok(org.post("combo_ukf", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("combo_ukf")]}))
    org.ok(org.post("combo_ukf", f"/api/lines/{line['id']}/consume", {
        "qty": 10, "dest": "D01", "ship_no": "XSCK-SELF-1", "photos": [org.photo("combo_ukf")],
    }))
    org.ok(org.post("combo_ukf", "/api/recon/run"))
    rec = next(d for d in org.ok(org.get("combo_ukf", "/api/recon/docs")) if d["erp_doc_no"] == doc["no"])
    org.ok(org.post("combo_ukf", f"/api/recon/docs/{rec['id']}/confirm"))
    closed = org.ok(org.post("combo_ukf", f"/api/recon/docs/{rec['id']}/close"))
    assert closed["state"] == "CLOSED"

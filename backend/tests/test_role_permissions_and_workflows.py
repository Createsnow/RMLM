"""按岗定责权限体系（原子权限点、RECON/APPROVER 独立岗位、RMLM_STRICT_SOD 内控开关）与领料退单/接单/撤绑/流转历史测试。"""
import asyncio
from datetime import timedelta

from sqlalchemy import select

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.main import init_db
from app.db.models import SysSetting, Todo, User
from app.core.security import hash_password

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
    """验证 /api/roles、/api/permissions、user.perms 以及纯 KEEPER / 纯 RECON / 纯 APPROVER 的按岗权限边界。"""
    roles = {r["code"]: r for r in org.ok(org.get("admin", "/api/roles"))}
    assert set(roles) == {"USER", "APPROVER", "KEEPER", "RECON", "FINANCE", "MANAGER", "ADMIN"}
    assert roles["USER"]["name"] == "申请人"
    assert roles["APPROVER"]["name"] == "审核员"
    assert roles["FINANCE"]["name"] == "关账复核员"
    assert roles["MANAGER"]["name"] == "管理员"
    assert not ({"WAREHOUSE", "DEPT_HEAD", "VP", "PROJECT_VIEW"} & set(roles))
    assert "dict:approve" in roles["MANAGER"]["perms"] and "recon:view" in roles["MANAGER"]["perms"]
    assert "sys:users" not in roles["MANAGER"]["perms"] and "recon:close" not in roles["MANAGER"]["perms"]
    assert roles["KEEPER"]["desc"] and {"issue:return_req", "wh:receive", "wh:location"} <= set(roles["KEEPER"]["perms"])
    assert "recon:claim" not in roles["KEEPER"]["perms"]
    assert "recon:claim" in roles["RECON"]["perms"] and "issue:bind" not in roles["RECON"]["perms"]
    assert "wh:receive" not in roles["RECON"]["perms"]
    assert "req:approve" in roles["APPROVER"]["perms"]

    perms_catalog = {p["code"] for p in org.ok(org.get("admin", "/api/permissions"))}
    assert {"issue:claim", "issue:return_req", "issue:unbind", "recon:claim", "req:approve"} <= perms_catalog

    # 创建三个纯单岗用户（不写死具体人，纯按岗位定权）
    _add_user("k_only", "纯领料专员", "USER,KEEPER", ref.user("head"))
    _add_user("r_only", "纯对账专员", "USER,RECON", ref.user("head"))
    _add_user("ap_only", "专职审核员", "USER,APPROVER")

    me_k = org.ok(org.get("k_only", "/api/auth/me"))
    assert "issue:bind" in me_k["perms"] and "recon:claim" not in me_k["perms"]
    me_r = org.ok(org.get("r_only", "/api/auth/me"))
    assert "recon:claim" in me_r["perms"] and "issue:bind" not in me_r["perms"]

    # 1. 纯 APPROVER（没有任何下属）收到待审核待办，可审核他人申请（decided_as=ROLE），不可审自己
    req = make_req(org, ref, who="a1")
    ap_todos = [t for t in org.ok(org.get("ap_only", "/api/todos")) if t["kind"] == "APPROVE" and t["ref_id"] == req["id"]]
    assert len(ap_todos) == 1
    assert any(r["id"] == req["id"] for r in org.ok(org.get("ap_only", "/api/requisitions?scope=approve")))
    decided = org.ok(org.post("ap_only", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    assert decided["status"] == "APPROVED" and decided["decided_as"] == "ROLE"

    own_req = make_req(org, ref, who="ap_only")
    assert all(r["id"] != own_req["id"] for r in org.ok(org.get("ap_only", "/api/requisitions?scope=approve")))
    assert org.post("ap_only", f"/api/requisitions/{own_req['id']}/decide", {"approve": True}).status_code == 403

    # 2. 纯 KEEPER 可以开单绑定与维护主数据，但不能跑对账、认领差异、发起冲销或双轨抽查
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

    assert org.post("k_only", "/api/recon/run").status_code == 403
    assert org.post("k_only", "/api/reversals", {"event_id": ev["id"], "reason": "越权测试"}).status_code == 403
    assert org.post("k_only", "/api/parallel/sample").status_code == 403
    # 纯 KEEPER 具备退料/报废单实物收货确认权限（原 WAREHOUSE 职能已并入 KEEPER），纯 RECON 无权
    tl_recv_doc = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2}], who="k_only")
    assert org.post("r_only", f"/api/erp/docs/{tl_recv_doc['id']}/receive").status_code == 403
    assert org.ok(org.post("k_only", f"/api/erp/docs/{tl_recv_doc['id']}/receive"))["received"] is True

    # 3. 纯 RECON 可以对账、认领差异、发起冲销、双轨抽查，但不能访问出库开单/绑定/退单/退料分摊/编辑主数据
    assert org.get("r_only", "/api/requisitions?scope=issue").status_code == 403
    assert org.post("r_only", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
    }).status_code == 403
    assert org.post("r_only", "/api/projects", {"code": "P-NO", "name": "无权新建"}).status_code == 403

    ll_diff = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}], who="k_only")
    org.ok(org.post("r_only", "/api/recon/run"))
    diff = next(d for d in org.ok(org.get("r_only", "/api/recon/diffs")) if d["erp_doc_no"] == ll_diff["no"])
    # 纯 RECON 收到对账差异待认领待办（按岗派单）
    r_todos = [t for t in org.ok(org.get("r_only", "/api/todos")) if t["kind"] == "RECON_CLAIM" and t["ref_id"] == diff["id"]]
    assert len(r_todos) == 1
    org.ok(org.post("r_only", f"/api/recon/diffs/{diff['id']}/claim"))
    rev = org.ok(org.post("r_only", "/api/reversals", {"event_id": ev["id"], "reason": "对账专员发起冲销"}))
    assert rev["status"] == "PENDING"
    par = org.ok(org.post("r_only", "/api/parallel/sample"))
    assert len(par["rows"]) >= 1

    # 4. 纯 APPROVER 可审核续期/改归还日及解冻账号
    new_due = (clock.today() + timedelta(days=40)).isoformat()
    org.ok(org.post("a1", f"/api/lines/{line['id']}/due-change", {"new_date": new_due, "reason": "项目延期"}))
    lreqs = org.ok(org.get("ap_only", "/api/line-requests"))
    assert any(x["line_id"] == line["id"] for x in lreqs)
    org.ok(org.post("ap_only", f"/api/line-requests/{lreqs[0]['id']}/decide", {"approve": True}))

    a1_uid = ref.user("a1")

    async def _freeze():
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_uid)).frozen = True
            await db.commit()

    asyncio.run(_freeze())
    assert org.ok(org.post("ap_only", f"/api/users/{ref.user('a1')}/unfreeze"))["frozen"] is False


def test_strict_sod_enforces_separation_even_for_admin(org, ref, monkeypatch):
    """开启 RMLM_STRICT_SOD=1 后，系统管理员同样受单据级职责分离约束（不可自审、不可自发自复冲销、不可自认自关差异）。"""
    monkeypatch.setattr(settings, "strict_sod", True)
    me = org.ok(org.get("admin", "/api/auth/me"))
    assert me["strict_sod"] is True

    # 1. 管理员不可审核自己的领料申请，但其他管理员/审核人可审
    req = make_req(org, ref, who="admin")
    assert all(r["id"] != req["id"] for r in org.ok(org.get("admin", "/api/requisitions?scope=approve")))
    assert org.ok(org.get("admin", f"/api/requisitions/{req['id']}"))["can_approve"] is False
    assert org.post("admin", f"/api/requisitions/{req['id']}/decide", {"approve": True}).status_code == 403
    org.ok(org.post("admin2", f"/api/requisitions/{req['id']}/decide", {"approve": True}))

    # 2. 管理员发起冲销后不可自己复核，须由另一位 IT 复核
    line = issue(org, ref, who="a1")
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {
        "qty": 2, "dest": "D01", "ship_no": "XSCK-SOD", "photos": [org.photo("a1")],
    }))
    ev = [e for e in out["events"] if e["etype"] == "CONSUME"][0]
    rev = org.ok(org.post("admin", "/api/reversals", {"event_id": ev["id"], "reason": "管理员发起"}))
    assert org.post("admin", f"/api/reversals/{rev['id']}/decide", {"approve": True}).status_code == 403
    org.ok(org.post("admin2", f"/api/reversals/{rev['id']}/decide", {"approve": True}))

    # 3. 管理员认领差异后不可自己关闭，须由财务或其他 IT 关闭
    ll = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 4}], who="admin")
    org.ok(org.post("admin", "/api/recon/run"))
    diff = next(d for d in org.ok(org.get("admin", "/api/recon/diffs")) if d["erp_doc_no"] == ll["no"])
    org.ok(org.post("admin", f"/api/recon/diffs/{diff['id']}/claim"))
    tz = erp_doc(org, "TZ", [{"material_code": "M-CABLE", "qty": -4, "ref_line_no": 1}], ref_doc_no=ll["no"], who="admin")
    org.ok(org.post("fin", f"/api/erp/docs/{tz['id']}/finance-approve"))
    body = {"reason_code": "C03", "method": "ADJUST", "ref": tz["no"]}
    r_self = org.post("admin", f"/api/recon/diffs/{diff['id']}/resolve", body)
    assert r_self.status_code == 400 and "认领人不能关闭" in r_self.json()["detail"]
    assert org.ok(org.post("fin", f"/api/recon/diffs/{diff['id']}/resolve", body))["state"] == "RESOLVED"


def test_keeper_issue_claim_lock_return_and_history_logs(org, ref):
    """领料专员接单锁定（防多专员撞单与在途改删）→ 释放 → 退单打回 → 申请人修改重提，全程流转日志留痕。"""
    _add_user("keeper2", "领料员二", "USER,KEEPER", ref.user("head"))

    req = make_req(org, ref, who="a1")
    rid = req["id"]
    org.ok(org.post("lead_a", f"/api/requisitions/{rid}/decide", {"approve": True, "note": "同意按需领用"}))

    # 1. 未接单前（含管理员）禁止手工绑定；keeper 接单锁定后，其他专员与未接管的管理员均不可绑定
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"])
    bind_body = {"req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"]}
    assert org.ok(org.get("keeper", f"/api/requisitions/{rid}"))["can_bind_issue"] is False
    assert org.ok(org.get("admin", f"/api/requisitions/{rid}"))["can_bind_issue"] is False
    for who in ("keeper", "admin"):
        r_un = org.post(who, "/api/erp/bind", bind_body)
        assert r_un.status_code == 400 and "先接单" in r_un.json()["detail"]

    claimed = org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))
    assert claimed["issue_claimed_by"] == "领料员"
    assert claimed["can_release_issue"] is True
    assert claimed["can_bind_issue"] is True
    assert org.ok(org.get("admin", f"/api/requisitions/{rid}"))["can_bind_issue"] is False

    # 接单期间：其他专员不可抢单、不可绑单、不可退单；管理员未接管也不可直接绑单；申请人不可修改/删除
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
    assert ret["returned_by"] == "领料员二" and "无库存" in ret["return_note"]
    assert ret["issue_claimed_by"] is None
    assert org.ok(org.get("a1", f"/api/requisitions/{rid}"))["can_edit"] is True
    assert org.ok(org.get("a1", f"/api/requisitions/{rid}"))["can_delete"] is False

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
    """未签收错绑允许领料专员撤销绑定并恢复待开单；已签收领用行禁止撤绑。"""
    req = make_req(org, ref, who="a1", qty=10)
    rid = req["id"]
    org.ok(org.post("lead_a", f"/api/requisitions/{rid}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"])
    line = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
    }))

    # 绑定后：未签收行可撤绑，且申请详情显示 can_unbind=True；非领料专员不可撤绑
    req_d = org.ok(org.get("keeper", f"/api/requisitions/{rid}"))
    assert req_d["items"][0]["lines"][0]["can_unbind"] is True
    assert org.post("a1", f"/api/erp/unbind/{line['id']}", {"reason": "无权"}).status_code == 403

    # 执行撤销绑定
    res = org.ok(org.post("keeper", f"/api/erp/unbind/{line['id']}", {"reason": "错绑单据行"}))
    assert res["ok"] is True and res["line_code"] == line["code"]
    assert org.get("keeper", f"/api/lines/{line['id']}").status_code == 404

    # 撤绑后：申请恢复无领用行、重新生成待开单待办、流转日志记录 BIND 与 UNBIND、ERP 行可重新绑定
    req_after = org.ok(org.get("keeper", f"/api/requisitions/{rid}"))
    assert req_after["has_lines"] is False
    assert [lg["action"] for lg in req_after["logs"]][-2:] == ["BIND", "UNBIND"]
    async def _check_has_issue_todo():
        async with dbmod.SessionLocal() as db:
            assert await db.scalar(select(Todo.id).where(
                Todo.ref_type == "req", Todo.ref_id == rid, Todo.kind == "ISSUE", Todo.state == "OPEN"
            )) is not None

    asyncio.run(_check_has_issue_todo())

    # 重新绑定并签收后，禁止撤销绑定
    line2 = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
    }))
    org.ok(org.post("a1", f"/api/lines/{line2['id']}/sign", {"photos": [org.photo("a1")]}))
    r_signed = org.post("keeper", f"/api/erp/unbind/{line2['id']}", {"reason": "已签收试图撤绑"})
    assert r_signed.status_code == 400 and "已签收" in r_signed.json()["detail"]


def test_init_db_one_time_recon_migration(org):
    """一次性升级迁移：存量 KEEPER 账号自动补齐 RECON，但迁移标记生效后不覆盖管理员后续手工拆分。"""
    uid = _add_user("legacy_keeper", "存量领料专员", "USER,KEEPER")

    async def _run():
        async with dbmod.SessionLocal() as db:
            flag = await db.get(SysSetting, "migrated_role_split_recon_v1")
            if flag:
                await db.delete(flag)
                await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            u = await db.get(User, uid)
            assert {"USER", "KEEPER", "RECON"} <= u.role_set
            # 管理员后续手工拆掉 RECON，再次 init_db 不应被回写
            u.roles = "KEEPER,USER"
            await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            u = await db.get(User, uid)
            assert u.role_set == {"USER", "KEEPER"}

    asyncio.run(_run())


def test_init_db_one_time_warehouse_merge_migration(org):
    """一次性升级迁移：存量 WAREHOUSE 账号自动平滑合并为 KEEPER，且不残留已移除角色代码。"""
    uid1 = _add_user("legacy_wh_only", "存量纯仓管", "USER,WAREHOUSE")
    uid2 = _add_user("legacy_wh_mix", "存量兼职仓管", "USER,FINANCE,WAREHOUSE")

    async def _run():
        async with dbmod.SessionLocal() as db:
            flag = await db.get(SysSetting, "migrated_role_merge_warehouse_v1")
            if flag:
                await db.delete(flag)
                await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            u1 = await db.get(User, uid1)
            u2 = await db.get(User, uid2)
            assert u1.role_set == {"USER", "KEEPER"}
            assert u2.role_set == {"USER", "FINANCE", "KEEPER"}
            # 迁移标记生效后再次启动不再改写已有角色
            u1.roles = "USER"
            await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, uid1)).role_set == {"USER"}

    asyncio.run(_run())


def test_init_db_one_time_simplify_manager_migration(org):
    """一次性升级迁移：存量 VP / DEPT_HEAD 平滑合并为 MANAGER，PROJECT_VIEW 清理并保留基础申请人角色。"""
    u_vp = _add_user("legacy_vp", "存量副总", "USER,VP")
    u_head = _add_user("legacy_head", "存量部门负责人", "USER,DEPT_HEAD")
    u_pm = _add_user("legacy_pm", "存量项目视图", "USER,PROJECT_VIEW")
    u_mix = _add_user("legacy_mix", "存量兼职项目视图", "USER,KEEPER,PROJECT_VIEW")

    async def _run():
        async with dbmod.SessionLocal() as db:
            flag = await db.get(SysSetting, "migrated_role_simplify_manager_v1")
            if flag:
                await db.delete(flag)
                await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, u_vp)).role_set == {"USER", "MANAGER"}
            assert (await db.get(User, u_head)).role_set == {"USER", "MANAGER"}
            assert (await db.get(User, u_pm)).role_set == {"USER"}
            assert (await db.get(User, u_mix)).role_set == {"USER", "KEEPER"}
            # 迁移标记生效后再次启动不覆盖管理员后续手工调整
            (await db.get(User, u_vp)).roles = "USER"
            await db.commit()
        await init_db()
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, u_vp)).role_set == {"USER"}

    asyncio.run(_run())


def test_top_level_manager_approval_fallback_skips_subordinate(org, ref):
    """顶层管理员（无直属上级）提交申请时，兜底路由不能落给自己的下属（即使下属也是 MANAGER）。"""
    req = make_req(org, ref, who="vp")
    assert req["approver"] != "负责人"
    assert req["approver"] in ("管理员", "管理员二")

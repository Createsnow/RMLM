"""领料申请修改、删除、批量删除及列表检索规则测试。"""
import asyncio
from datetime import timedelta

from sqlalchemy import select

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.db.models import ReqItem, Requisition, Todo, User

from .helpers import erp_doc, make_req


def _edit_body(ref, **overrides):
    body = {
        "project_id": ref.project("PDJ001"),
        "reason_code": "R02",
        "remark": "修改后的验证明细",
        "expected_return": (clock.today() + timedelta(days=20)).isoformat(),
        "long_cycle": False,
        "long_cycle_months": None,
        "items": [{"material_id": ref.material("M-MPO"), "qty": 4}],
    }
    body.update(overrides)
    return body


def test_edit_pending_requisition_and_permissions(org, ref):
    req = make_req(org, ref, who="a1")
    rid = req["id"]
    assert req["project_id"] == ref.project("PDJ001")
    assert req["has_lines"] is False
    assert req["can_edit"] is True and req["can_delete"] is True

    # 列表中也带有权限标记
    mine = org.ok(org.get("a1", "/api/requisitions?scope=mine"))
    row = next(r for r in mine if r["id"] == rid)
    assert row["can_edit"] is True and row["can_delete"] is True and row["has_lines"] is False

    # 非本人/代申请人/管理员不可修改或删除
    for who in ("a2", "lead_a", "keeper", "b1"):
        assert org.put(who, f"/api/requisitions/{rid}", _edit_body(ref)).status_code == 403
        assert org.c.delete(f"/api/requisitions/{rid}", headers=org._h(who)).status_code == 403
    visible_a2 = org.ok(org.get("a2", f"/api/requisitions/{rid}"))
    assert visible_a2["can_edit"] is False and visible_a2["can_delete"] is False

    # 本人修改待审核申请：切换为长周期并新增物料项，保留待审核状态与原提交时间，更新待办标题
    old_created_at = req["created_at"]
    clock.advance(timedelta(hours=2))
    updated = org.ok(org.put("a1", f"/api/requisitions/{rid}", _edit_body(
        ref,
        long_cycle=True,
        long_cycle_months=6,
        items=[
            {"material_id": ref.material("M-CABLE"), "qty": 15},
            {"material_id": ref.material("M-MPO"), "qty": 3},
        ],
    )))
    assert updated["status"] == "PENDING"
    assert updated["reason_code"] == "R02"
    assert updated["remark"] == "修改后的验证明细"
    assert updated["long_cycle"] is True and updated["long_cycle_months"] == 6
    assert updated["created_at"] == old_created_at
    assert [(it["material_code"], it["qty"]) for it in updated["items"]] == [("M-CABLE", "15"), ("M-MPO", "3")]

    lead_a_id = ref.user("lead_a")

    async def _check_approve_todo():
        async with dbmod.SessionLocal() as db:
            todos = list((await db.scalars(select(Todo).where(
                Todo.ref_type == "req", Todo.ref_id == rid, Todo.kind == "APPROVE", Todo.state == "OPEN"
            ))).all())
            assert todos and all("长周期" in t.title for t in todos)
            assert any(t.user_id == lead_a_id for t in todos)

    asyncio.run(_check_approve_todo())

    # 参数校验与创建一致
    assert org.put("a1", f"/api/requisitions/{rid}", _edit_body(ref, remark="  ")).status_code == 400
    assert org.put("a1", f"/api/requisitions/{rid}", _edit_body(ref, project_id=ref.project("PDJ999"))).status_code == 400
    assert org.put("a1", f"/api/requisitions/{rid}", _edit_body(
        ref, expected_return=(clock.today() - timedelta(days=1)).isoformat()
    )).status_code == 400
    assert org.put("a1", f"/api/requisitions/{rid}", _edit_body(ref, items=[])).status_code == 400

    # 系统管理员可修改他人待审核申请并通知使用人
    org.ok(org.put("admin", f"/api/requisitions/{rid}", _edit_body(ref, remark="管理员协助修正")))
    a1_notices = [t["title"] for t in org.ok(org.get("a1", "/api/todos")) if t["is_notice"]]
    assert any("修改了领料申请" in title and req["no"] in title for title in a1_notices)

    # 代申请人（同组 a2 代 a1 申请）可查看、修改与删除
    proxy_req = make_req(org, ref, who="a2", user_id=ref.user("a1"))
    p_detail = org.ok(org.get("a2", f"/api/requisitions/{proxy_req['id']}"))
    assert p_detail["can_edit"] is True and p_detail["can_delete"] is True
    org.ok(org.put("a2", f"/api/requisitions/{proxy_req['id']}", _edit_body(ref, remark="代申请人更新")))
    org.ok(org.c.delete(f"/api/requisitions/{proxy_req['id']}", headers=org._h("a2")))
    assert org.get("a1", f"/api/requisitions/{proxy_req['id']}").status_code == 404


def test_edit_rejected_cancelled_and_approved_unissued_resets_to_pending(org, ref):
    # 1. 已驳回修改后重新进入待审核，清空审核结果并重新计时
    r_rej = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_rej['id']}/decide", {"approve": False, "note": "数量偏多"}))
    clock.advance(timedelta(days=2))
    resub = org.ok(org.put("a1", f"/api/requisitions/{r_rej['id']}", _edit_body(ref, remark="已调减数量")))
    assert resub["status"] == "PENDING"
    assert resub["decided_by"] is None and resub["decided_at"] is None and resub["decision_note"] is None
    assert resub["created_at"] != r_rej["created_at"]
    assert any(r["id"] == r_rej["id"] for r in org.ok(org.get("lead_a", "/api/requisitions?scope=approve")))

    # 2. 已撤回（未开单）修改后重新进入待审核
    r_can = make_req(org, ref, who="a1")
    org.ok(org.post("a1", f"/api/requisitions/{r_can['id']}/cancel"))
    resub_can = org.ok(org.put("a1", f"/api/requisitions/{r_can['id']}", _edit_body(ref, remark="撤回后重提")))
    assert resub_can["status"] == "PENDING"

    # 3. 已通过（未开单）：审核通过状态下全员（含管理员）禁止直接修改、撤回、删除；
    #    必须由领料对账员退单打回（RETURNED）回到提交申请节点后，才可修改重提或删除；重提后待审也恢复可撤回/可删除
    r_app = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_app['id']}/decide", {"approve": True}))

    async def _check_issue_todos():
        async with dbmod.SessionLocal() as db:
            issue_todos = list((await db.scalars(select(Todo).where(
                Todo.ref_type == "req", Todo.ref_id == r_app["id"], Todo.kind == "ISSUE", Todo.state == "OPEN"
            ))).all())
            assert len(issue_todos) == 1

    asyncio.run(_check_issue_todos())

    for who in ("a1", "admin"):
        d_app = org.ok(org.get(who, f"/api/requisitions/{r_app['id']}"))
        assert d_app["passed_first_node"] is True
        assert d_app["can_edit"] is False and d_app["can_cancel"] is False
        assert d_app["can_delete"] is (who == "admin")
        r_put = org.put(who, f"/api/requisitions/{r_app['id']}", _edit_body(
            ref, items=[{"material_id": ref.material("M-CABLE"), "qty": 20}]
        ))
        assert r_put.status_code == 400 and "退单打回" in r_put.json()["detail"]
        r_can_try = org.post(who, f"/api/requisitions/{r_app['id']}/cancel")
        assert r_can_try.status_code == 400 and "已通过审核" in r_can_try.json()["detail"]

    # 领料对账员退单打回后，关闭待开单待办；退单态回到提交申请节点，允许修改重提或删除（不可撤回）
    org.ok(org.post("keeper", f"/api/requisitions/{r_app['id']}/return", {"reason": "数量需调整"}))
    d_ret = org.ok(org.get("a1", f"/api/requisitions/{r_app['id']}"))
    assert d_ret["status"] == "RETURNED" and d_ret["passed_first_node"] is True
    assert d_ret["can_edit"] is True and d_ret["can_delete"] is True and d_ret["can_cancel"] is False
    assert org.post("a1", f"/api/requisitions/{r_app['id']}/cancel").status_code == 400

    resub_app = org.ok(org.put("a1", f"/api/requisitions/{r_app['id']}", _edit_body(
        ref, items=[{"material_id": ref.material("M-CABLE"), "qty": 20}]
    )))
    assert resub_app["status"] == "PENDING" and resub_app["decided_by"] is None
    assert resub_app["passed_first_node"] is True
    assert resub_app["can_edit"] is True and resub_app["can_delete"] is True and resub_app["can_cancel"] is True

    async def _check_after_resub():
        async with dbmod.SessionLocal() as db:
            assert await db.scalar(select(Todo.id).where(
                Todo.ref_type == "req", Todo.ref_id == r_app["id"], Todo.kind == "ISSUE", Todo.state == "OPEN"
            )) is None
            assert await db.scalar(select(Todo.id).where(
                Todo.ref_type == "req", Todo.ref_id == r_app["id"], Todo.kind == "APPROVE", Todo.state == "OPEN"
            )) is not None

    asyncio.run(_check_after_resub())

    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 20}], remark=r_app["no"])
    r_bind = org.post("keeper", "/api/erp/bind", {
        "req_item_id": resub_app["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
        "expected_qty": doc["lines"][0]["qty"],
    })
    assert r_bind.status_code == 400 and "审核" in r_bind.json()["detail"]

    # 冻结账号不可修改/重提
    a1_uid = ref.user("a1")

    async def _freeze_a1():
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_uid)).frozen = True
            await db.commit()

    asyncio.run(_freeze_a1())
    r_frz = org.put("a1", f"/api/requisitions/{r_app['id']}", _edit_body(ref))
    assert r_frz.status_code == 400 and "冻结" in r_frz.json()["detail"]


def test_delete_unissued_requisitions_and_wecom_todo_closing(org, ref, monkeypatch):
    # 1. 待审核、已驳回、已撤回、已退单，以及退单重提后的待审核/再撤回/再驳回申请（未开单）均可删除；
    #    仅「已通过」状态（即使未开单）禁止直接删除，须先退单打回
    r_pen = make_req(org, ref, who="a1")
    r_app = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_app['id']}/decide", {"approve": True}))
    r_rej = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_rej['id']}/decide", {"approve": False, "note": "作废"}))
    r_can = make_req(org, ref, who="a1")
    org.ok(org.post("a1", f"/api/requisitions/{r_can['id']}/cancel"))

    # 已通过未开单 -> 退单打回 -> 可删除（无权人员仍 403）
    r_ret = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_ret['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r_ret['id']}/return", {"reason": "仓库缺料退单"}))
    assert org.c.delete(f"/api/requisitions/{r_ret['id']}", headers=org._h("a2")).status_code == 403
    assert org.c.delete(f"/api/requisitions/{r_ret['id']}", headers=org._h("keeper")).status_code == 403

    # 已退单 -> 重提为待审核 -> 撤回（撤单）-> 可删除
    r_ret_can = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_ret_can['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r_ret_can['id']}/return", {"reason": "退单调整"}))
    org.ok(org.put("a1", f"/api/requisitions/{r_ret_can['id']}", _edit_body(ref, remark="退单后重提待撤")))
    assert org.ok(org.post("a1", f"/api/requisitions/{r_ret_can['id']}/cancel")) == {"ok": True}

    # 已退单 -> 重提为待审核 -> 再驳回 -> 可删除
    r_ret_rej = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_ret_rej['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r_ret_rej['id']}/return", {"reason": "退单再议"}))
    org.ok(org.put("a1", f"/api/requisitions/{r_ret_rej['id']}", _edit_body(ref, remark="退单重提")))
    org.ok(org.post("lead_a", f"/api/requisitions/{r_ret_rej['id']}/decide", {"approve": False, "note": "取消需求"}))

    # 已退单 -> 重提为待审核 -> 直接删除
    r_ret_pen = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_ret_pen['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r_ret_pen['id']}/return", {"reason": "退单重填"}))
    org.ok(org.put("a1", f"/api/requisitions/{r_ret_pen['id']}", _edit_body(ref, remark="重提后直接删")))

    # 已绑定未签收 -> 撤销绑定 -> 仍为 APPROVED 不可删 -> 退单打回 -> 可删除
    r_unbind_ret = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{r_unbind_ret['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r_unbind_ret['id']}/issue-claim"))
    doc_ub = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=r_unbind_ret["no"])
    ln_ub = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": r_unbind_ret["items"][0]["id"], "erp_line_id": doc_ub["lines"][0]["id"],
        "expected_qty": doc_ub["lines"][0]["qty"],
    }))
    assert org.c.delete(f"/api/requisitions/{r_unbind_ret['id']}", headers=org._h("a1")).status_code == 400
    org.ok(org.post("keeper", f"/api/erp/unbind/{ln_ub['id']}", {"reason": "错绑撤绑"}))
    assert org.c.delete(f"/api/requisitions/{r_unbind_ret['id']}", headers=org._h("a1")).status_code == 400
    org.ok(org.post("keeper", f"/api/requisitions/{r_unbind_ret['id']}/return", {"reason": "撤绑后退单"}))

    # 普通申请人不可直接删除已审核通过（未退单）的申请；系统管理员可直接删除
    r_del_app_a1 = org.c.delete(f"/api/requisitions/{r_app['id']}", headers=org._h("a1"))
    assert r_del_app_a1.status_code == 400 and "退单打回" in r_del_app_a1.json()["detail"]
    assert org.ok(org.c.delete(f"/api/requisitions/{r_app['id']}", headers=org._h("admin"))) == {"ok": True}
    assert org.get("a1", f"/api/requisitions/{r_app['id']}").status_code == 404

    for req in (r_pen, r_rej, r_can, r_ret, r_ret_can, r_ret_rej, r_ret_pen, r_unbind_ret):
        assert org.ok(org.c.delete(f"/api/requisitions/{req['id']}", headers=org._h("a1"))) == {"ok": True}
        assert org.get("a1", f"/api/requisitions/{req['id']}").status_code == 404
        async def _verify_deleted(req_id=req["id"]):
            async with dbmod.SessionLocal() as db:
                assert await db.get(Requisition, req_id) is None
                assert await db.scalar(select(ReqItem.id).where(ReqItem.req_id == req_id)) is None
                assert await db.scalar(select(Todo.id).where(Todo.ref_type == "req", Todo.ref_id == req_id)) is None

        asyncio.run(_verify_deleted())

    # 2. 已绑定企微原生待办的记录在删除申请时转为 CLOSING 并解除 ref_id，保证后台能向企微销项
    monkeypatch.setattr(settings, "wecom_corp_id", "ww_test")
    monkeypatch.setattr(settings, "wecom_agent_id", 1000001)
    monkeypatch.setattr(settings, "wecom_secret", "sec_test")
    r_wx = make_req(org, ref, who="a1")

    async def _bind_wx_todo():
        async with dbmod.SessionLocal() as db:
            t = await db.scalar(select(Todo).where(
                Todo.ref_type == "req", Todo.ref_id == r_wx["id"], Todo.kind == "APPROVE", Todo.state == "OPEN"
            ))
            assert t is not None
            t_id = t.id
            t.wecom_todo_id = "wx_todo_req_del_1"
            t.wecom_todo_state = "OPEN"
            await db.commit()
            return t_id

    tid = asyncio.run(_bind_wx_todo())

    assert org.ok(org.c.delete(f"/api/requisitions/{r_wx['id']}", headers=org._h("a1"))) == {"ok": True}

    async def _check_wx_closing():
        async with dbmod.SessionLocal() as db:
            assert await db.get(Requisition, r_wx["id"]) is None
            t = await db.get(Todo, tid)
            assert t is not None
            assert t.state == "DONE"
            assert t.wecom_todo_state == "CLOSING"
            assert t.ref_type is None and t.ref_id is None

    asyncio.run(_check_wx_closing())


def test_issued_requisition_cannot_be_edited_or_deleted(org, ref):
    req = make_req(org, ref, who="a1", items=[
        {"material_id": ref.material("M-CABLE"), "qty": 10},
        {"material_id": ref.material("M-MPO"), "qty": 2},
    ])
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    # 仅部分开单（第一项物料绑定 ERP 单）
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=req["no"])
    org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
        "expected_qty": doc["lines"][0]["qty"],
    }))

    for who in ("a1", "admin"):
        detail = org.ok(org.get(who, f"/api/requisitions/{req['id']}"))
        assert detail["has_lines"] is True and detail["passed_first_node"] is True
        assert detail["can_edit"] is False and detail["can_cancel"] is False
        assert detail["can_delete"] is (who == "admin")
        r_put = org.put(who, f"/api/requisitions/{req['id']}", _edit_body(ref))
        assert r_put.status_code == 400 and "已开单" in r_put.json()["detail"]
        r_can = org.post(who, f"/api/requisitions/{req['id']}/cancel")
        assert r_can.status_code == 400 and "已通过审核" in r_can.json()["detail"]
    # 普通申请人仍不可删除已开单申请
    r_del_a1 = org.c.delete(f"/api/requisitions/{req['id']}", headers=org._h("a1"))
    assert r_del_a1.status_code == 400 and "已开单" in r_del_a1.json()["detail"]

    # 无权人员仍返回 403
    assert org.put("a2", f"/api/requisitions/{req['id']}", _edit_body(ref)).status_code == 403
    assert org.c.delete(f"/api/requisitions/{req['id']}", headers=org._h("a2")).status_code == 403
    assert org.post("a2", f"/api/requisitions/{req['id']}/cancel").status_code == 403

    # 系统管理员可直接强制删除已开单申请并级联清理领用行
    r_del_adm = org.ok(org.c.delete(f"/api/requisitions/{req['id']}", headers=org._h("admin")))
    assert r_del_adm["ok"] is True and r_del_adm["deleted_lines"] == 1
    assert org.get("admin", f"/api/requisitions/{req['id']}").status_code == 404


def test_batch_delete_and_list_search(org, ref):
    r1 = make_req(org, ref, who="a1", remark="特殊备注ALPHA")
    r2 = make_req(org, ref, who="a1", remark="已开单不可删")
    org.ok(org.post("lead_a", f"/api/requisitions/{r2['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r2['id']}/issue-claim"))
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}], remark=r2["no"])
    org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": r2["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
        "expected_qty": doc["lines"][0]["qty"],
    }))
    r3 = make_req(org, ref, who="b1", remark="乙组申请")

    # 列表检索：支持按备注、项目名、使用人姓名、申请号搜索，以及按状态过滤
    assert [r["id"] for r in org.ok(org.get("admin", "/api/requisitions?scope=all&q=ALPHA"))] == [r1["id"]]
    assert [r["id"] for r in org.ok(org.get("admin", "/api/requisitions?scope=all&q=组员乙一"))] == [r3["id"]]
    assert len(org.ok(org.get("admin", "/api/requisitions?scope=all&q=测试项目一"))) == 3
    assert [r["id"] for r in org.ok(org.get("admin", "/api/requisitions?scope=all&status=APPROVED"))] == [r2["id"]]

    # 空列表校验
    assert org.post("a1", "/api/requisitions/batch-delete", {"ids": []}).status_code == 400

    # 普通用户批量删除：可删自己的未开单申请，自动跳过已开单与他人的申请
    res = org.ok(org.post("a1", "/api/requisitions/batch-delete", {"ids": [r1["id"], r2["id"], r3["id"]]}))
    assert res["deleted"] == 1
    skip_map = {s["id"]: s["reason"] for s in res["skipped"]}
    assert "已开单" in skip_map[r2["id"]]
    assert "无权" in skip_map[r3["id"]]
    assert org.get("a1", f"/api/requisitions/{r1['id']}").status_code == 404

    # 管理员批量删除：可删除流程中任意状态的申请（含他人的待审核、已退单、已通过与已开单申请）
    r4_app = make_req(org, ref, who="a1", remark="已过审未开单管理员可批删")
    org.ok(org.post("lead_a", f"/api/requisitions/{r4_app['id']}/decide", {"approve": True}))
    r5_ret = make_req(org, ref, who="a1", remark="退单后可批量删除")
    org.ok(org.post("lead_a", f"/api/requisitions/{r5_ret['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r5_ret['id']}/return", {"reason": "退单清理"}))
    res_admin = org.ok(org.post("admin", "/api/requisitions/batch-delete", {
        "ids": [r2["id"], r3["id"], r4_app["id"], r5_ret["id"]],
    }))
    assert res_admin["deleted"] == 4
    assert res_admin["skipped"] == []
    assert res_admin["deleted_lines"] == 1
    for rid in (r2["id"], r3["id"], r4_app["id"], r5_ret["id"]):
        assert org.get("admin", f"/api/requisitions/{rid}").status_code == 404


def test_customer_code_filled_by_applicant_not_project(org, ref):
    """客户代码不在基础资料项目维护，改为由申请人在提交/修改申请时填写，并在台账与列表检索中生效。"""
    import io
    from openpyxl import Workbook

    # 1. 基础资料项目创建、列表与导入均不再包含客户代码
    org.ok(org.post("keeper", "/api/projects", {"code": "PDJ-NEW", "name": "无客户代码项目", "closed": False}))
    projs = org.ok(org.get("a1", "/api/projects?include_closed=true"))
    proj_row = next(p for p in projs if p["code"] == "PDJ-NEW")
    assert "customer_code" not in proj_row and proj_row["closed"] is False

    # Excel 导入支持新版 3 列（编码|名称|已结项）与历史 4 列（编码|名称|客户代码|已结项）
    wb_new = Workbook()
    ws = wb_new.active
    ws.append(["编码", "名称", "已结项(是/否)"])
    ws.append(["PDJ-IMP1", "导入项目一", "否"])
    ws.append(["PDJ-IMP2", "导入项目二", "是"])
    buf_new = io.BytesIO()
    wb_new.save(buf_new)
    res_imp = org.ok(org.c.post(
        "/api/master/import/project",
        headers=org._h("keeper"),
        files={"file": ("projects.xlsx", buf_new.getvalue(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ))
    assert res_imp["count"] == 2

    wb_old = Workbook()
    ws_old = wb_old.active
    ws_old.append(["编码", "名称", "客户代码", "已结项(是/否)"])
    ws_old.append(["PDJ-IMP3", "旧模板导入", "9999", "是"])
    buf_old = io.BytesIO()
    wb_old.save(buf_old)
    res_old = org.ok(org.c.post(
        "/api/master/import/project",
        headers=org._h("keeper"),
        files={"file": ("projects_old.xlsx", buf_old.getvalue(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ))
    assert res_old["count"] == 1
    by_code = {p["code"]: p for p in org.ok(org.get("a1", "/api/projects?include_closed=true"))}
    assert by_code["PDJ-IMP1"]["closed"] is False
    assert by_code["PDJ-IMP2"]["closed"] is True
    assert by_code["PDJ-IMP3"]["closed"] is True and "customer_code" not in by_code["PDJ-IMP3"]

    # 2. 申请人提交申请：可留空、可手填（自动去空格）、超 32 字符拦截
    r_blank = make_req(org, ref, who="a1", customer_code="   ")
    assert r_blank["customer_code"] is None

    r_too_long = org.post("a1", "/api/requisitions", _edit_body(ref, customer_code="C" * 33))
    assert r_too_long.status_code == 400 and "32" in r_too_long.json()["detail"]

    r_cust = make_req(org, ref, who="a1", customer_code="  1195  ")
    assert r_cust["customer_code"] == "1195"

    # 3. 列表支持按客户代码搜索
    hits = org.ok(org.get("a1", "/api/requisitions?scope=mine&q=1195"))
    assert [r["id"] for r in hits] == [r_cust["id"]]

    # 4. 修改申请可更新或清空客户代码
    updated = org.ok(org.put("a1", f"/api/requisitions/{r_cust['id']}", _edit_body(ref, customer_code="  2088 ")))
    assert updated["customer_code"] == "2088"
    cleared = org.ok(org.put("a1", f"/api/requisitions/{r_blank['id']}", _edit_body(ref, customer_code="")))
    assert cleared["customer_code"] is None

    # 5. 开单生成领用行后，台账列表与详情均返回申请中填写的客户代码
    org.ok(org.post("lead_a", f"/api/requisitions/{r_cust['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{r_cust['id']}/issue-claim"))
    doc = erp_doc(org, "LL", [{"material_code": "M-MPO", "qty": 4}], remark=r_cust["no"])
    line = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": updated["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
        "expected_qty": doc["lines"][0]["qty"],
    }))
    assert line["customer_code"] == "2088"
    line_detail = org.ok(org.get("a1", f"/api/lines/{line['id']}"))
    assert line_detail["customer_code"] == "2088"
    all_lines = org.ok(org.get("a1", "/api/lines?scope=mine"))
    assert next(x for x in all_lines if x["id"] == line["id"])["customer_code"] == "2088"

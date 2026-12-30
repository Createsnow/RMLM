"""系统管理员可删除流程中任何任务（任意状态领料申请、任意状态领用台账行、延期/冲销任务与待办记录）。"""
import asyncio
from datetime import date, timedelta

from sqlalchemy import select

from app import db as dbmod
from app.core import clock
from app.core.config import settings
from app.db.models import DocAlloc, DocRecon, ErpDoc, ErpLine, Event, LedgerLine, MaterialCode, ReqItem, Requisition, Todo
from app.platform.common import add_todo

from .helpers import erp_doc, issue, make_req


def test_admin_cascade_delete_full_lifecycle_requisition_even_after_close(org, ref):
    """管理员可强制删除已签收、已拆分、已退库核销且关联单据已逐单关账与月末关账的领料申请：
    级联清理全部领用行（含拆分子行）、物料码、事件、退库分摊与待办；保留金蝶单据镜像、释放绑定/分摊并刷新对账。"""
    # 1. 上月（2026-10）走完：申请 → 审核 → 开单绑定 → 签收 → 拆分 → 耗用 → 退库 → 退库单核销 → 逐单关账 → 月末关账
    req = make_req(org, ref, who="a1", items=[{"material_id": ref.material("M-CABLE"), "qty": 10}])
    rid = req["id"]
    org.ok(org.post("lead_a", f"/api/requisitions/{rid}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{rid}/issue-claim"))
    ll = erp_doc(
        org,
        "LL",
        [{"material_code": "M-CABLE", "qty": 10}],
        doc_date=date(2026, 10, 15),
        remark=req["no"],
    )
    parent_line = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"],
        "erp_line_id": ll["lines"][0]["id"],
        "expected_qty": ll["lines"][0]["qty"],
    }))
    org.ok(org.post("a1", f"/api/lines/{parent_line['id']}/sign", {"photos": [org.photo("a1")]}))
    # 拆分 4 米出子行，父行余 6 米；父行退库 6 米并核销退库单 TL
    split_res = org.ok(org.post("a1", f"/api/lines/{parent_line['id']}/split", {
        "pieces": [4], "loss_qty": 0, "photos": [org.photo("a1")],
    }))
    child_id = split_res["children"][0]["id"]
    org.ok(org.post("a1", f"/api/lines/{child_id}/consume", {
        "qty": 4, "dest": "D02", "photos": [org.photo("a1")],
    }))
    ret_out = org.ok(org.post("a1", f"/api/lines/{parent_line['id']}/return", {
        "qty": 6, "photos": [org.photo("a1")],
    }))
    ret_ev = next(e for e in ret_out["events"] if e["etype"] == "RETURN")
    tl = erp_doc(
        org,
        "TL",
        [{"material_code": "M-CABLE", "qty": 6, "src_bill_no": ll["no"]}],
        doc_date=date(2026, 10, 20),
    )
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": tl["id"], "event_ids": [ret_ev["id"]]}))
    org.ok(org.post("keeper", f"/api/erp/docs/{tl['id']}/receive"))

    # 对账确认 + 逐单关账 + 月末总关账（2026-10）
    org.ok(org.post("keeper", "/api/recon/run"))
    rec = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ll["no"])
    org.ok(org.post("keeper", f"/api/recon/docs/{rec['id']}/confirm", {"note": "核对无误"}))
    org.ok(org.post("fin", f"/api/recon/docs/{rec['id']}/close", {"note": "单据关账"}))
    closed = org.ok(org.post("fin", "/api/recon/close/2026-10"))
    assert closed["closed"] is True

    # 非管理员均无法删除
    assert org.c.delete(f"/api/requisitions/{rid}", headers=org._h("a1")).status_code == 400
    assert org.c.delete(f"/api/requisitions/{rid}", headers=org._h("keeper")).status_code == 403
    assert org.c.delete(f"/api/requisitions/{rid}", headers=org._h("fin")).status_code == 403

    # 2. 系统管理员强制删除该申请（尽管已签收、已拆分、已退库核销、已逐单关账且所在月份已关账）
    res = org.ok(org.c.delete(f"/api/requisitions/{rid}", headers=org._h("admin")))
    assert res["ok"] is True
    assert res["deleted_lines"] == 2
    assert res["deleted_events"] >= 4
    assert res["deleted_allocs"] == 1
    assert org.get("admin", f"/api/requisitions/{rid}").status_code == 404
    assert org.get("admin", f"/api/lines/{parent_line['id']}").status_code == 404
    assert org.get("admin", f"/api/lines/{child_id}").status_code == 404

    # 3. 校验底层库表：中台流程数据彻底清理，金蝶单据镜像完好保留，原 ERP 出库/退库行均已释放，对账已刷新
    ll_id, tl_id = ll["id"], tl["id"]
    ll_line_id = ll["lines"][0]["id"]
    p_id, c_id = parent_line["id"], child_id

    async def _verify_db():
        async with dbmod.SessionLocal() as db:
            assert await db.get(Requisition, rid) is None
            assert await db.scalar(select(ReqItem.id).where(ReqItem.req_id == rid)) is None
            assert await db.scalar(select(LedgerLine.id).where(LedgerLine.id.in_([p_id, c_id]))) is None
            assert await db.scalar(select(MaterialCode.id).where(MaterialCode.line_id.in_([p_id, c_id]))) is None
            assert await db.scalar(select(Event.id).where(Event.line_id.in_([p_id, c_id]))) is None
            assert await db.scalar(select(DocAlloc.id)) is None
            assert await db.scalar(select(Todo.id).where(Todo.ref_type == "req", Todo.ref_id == rid)) is None
            assert await db.scalar(select(Todo.id).where(Todo.ref_type == "line", Todo.ref_id.in_([p_id, c_id]))) is None
            # 金蝶只读单据镜像完好保留
            assert await db.get(ErpDoc, ll_id) is not None
            assert await db.get(ErpDoc, tl_id) is not None
            assert await db.get(ErpLine, ll_line_id) is not None
            # 保留原月结的确认和关账记录，退出正式清单。
            rec_after = await db.scalar(select(DocRecon).where(DocRecon.erp_doc_id == ll_id))
            assert rec_after is not None and rec_after.check_status == "MATCHED"
            assert rec_after.state == "CLOSED" and rec_after.close_note == "单据关账"

    asyncio.run(_verify_db())
    assert org.ok(org.get("fin", "/api/recon/docs")) == []

    # 管理员删除申请不会重新打开已月结的月份，不能让新申请沿用旧关账结论。
    req_new = make_req(org, ref, who="a1", items=[{"material_id": ref.material("M-CABLE"), "qty": 10}])
    org.ok(org.post("lead_a", f"/api/requisitions/{req_new['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req_new['id']}/issue-claim"))
    rebound = org.post("keeper", "/api/erp/bind", {
        "req_item_id": req_new["items"][0]["id"],
        "erp_line_id": ll_line_id,
        "expected_qty": ll["lines"][0]["qty"],
    })
    assert rebound.status_code == 400 and "已关账" in rebound.json()["detail"]


def test_admin_delete_single_and_batch_ledger_lines(org, ref):
    """管理员可单独删除或批量删除任意状态领用台账行（含拆分子行、锁行、已结案、双轨抽查样本）；
    删子行不影响父行，删父行级联删子行并在所属申请记录留痕；非管理员 403。"""
    # 1. 创建父行并拆出两个子行
    parent = issue(org, ref, who="a1", qty=10)
    assert org.ok(org.get("a1", f"/api/lines/{parent['id']}"))["actions"]["delete"] is False
    assert org.ok(org.get("admin", f"/api/lines/{parent['id']}"))["actions"]["delete"] is True

    split_res = org.ok(org.post("a1", f"/api/lines/{parent['id']}/split", {
        "pieces": [3, 2], "loss_qty": 0, "photos": [org.photo("a1")],
    }))
    c1_id, c2_id = split_res["children"][0]["id"], split_res["children"][1]["id"]

    # 抽入双轨抽查，验证删行后 /api/parallel 不崩溃
    org.ok(org.post("keeper", "/api/parallel/sample"))
    assert org.get("keeper", "/api/parallel").status_code == 200

    # 非管理员无权单删或批删领用行
    for who in ("a1", "keeper", "fin", "lead_a"):
        assert org.c.delete(f"/api/lines/{parent['id']}", headers=org._h(who)).status_code == 403
        assert org.post(who, "/api/lines/batch-delete", {"ids": [parent["id"]]}).status_code == 403

    # 2. 单独删除子行 c1：不影响父行与另一子行 c2
    r_c1 = org.ok(org.c.delete(f"/api/lines/{c1_id}?reason=清理误拆测试子行", headers=org._h("admin")))
    assert r_c1["ok"] is True and r_c1["deleted_lines"] == 1
    assert org.get("admin", f"/api/lines/{c1_id}").status_code == 404
    assert org.get("admin", f"/api/lines/{parent['id']}").status_code == 200
    assert org.get("admin", f"/api/lines/{c2_id}").status_code == 200

    # 3. 批量删除（同时勾选父行与剩余子行 c2，以及另一条未签收行）应自动去重级联删除且不报错
    unsigned_line = issue(org, ref, who="b1", approver="lead_b", qty=5, sign=False)
    r_batch = org.ok(org.post("admin", "/api/lines/batch-delete", {
        "ids": [parent["id"], c2_id, unsigned_line["id"]],
        "reason": "批量清理测试数据",
    }))
    assert r_batch["ok"] is True
    assert r_batch["deleted_lines"] == 3
    for lid in (parent["id"], c2_id, unsigned_line["id"]):
        assert org.get("admin", f"/api/lines/{lid}").status_code == 404

    # 所属申请记录管理员删行留痕，且双轨抽查查询正常不报错
    req_detail = org.ok(org.get("admin", f"/api/requisitions/{parent['requisition_id']}"))
    assert any(lg["action"] == "ADMIN_DELETE_LINE" for lg in req_detail["logs"])
    assert org.get("keeper", "/api/parallel").status_code == 200

    # 空列表返回 400，不存在行返回 404
    assert org.post("admin", "/api/lines/batch-delete", {"ids": []}).status_code == 400
    assert org.c.delete("/api/lines/999999", headers=org._h("admin")).status_code == 404


def test_admin_delete_line_requests_and_reversals(org, ref):
    """管理员可删除待审核的续期/改归还日任务与待复核/已驳回的冲销任务；已生效冲销禁止单独删除；非管理员 403。"""
    line = issue(org, ref, who="a1", qty=10)
    # 1. 提交改归还日申请
    new_date = (clock.today() + timedelta(days=45)).isoformat()
    org.ok(org.post("a1", f"/api/lines/{line['id']}/due-change", {"new_date": new_date, "reason": "测试改期"}))
    manage = "/api/line-requests?scope=manage"
    assert org.get("lead_a", manage).status_code == 403
    assert org.ok(org.get("admin", "/api/line-requests")) == []
    lreqs = org.ok(org.get("admin", manage))
    assert len(lreqs) == 1 and lreqs[0]["can_approve"] is False
    lreq_id = lreqs[0]["id"]
    assert org.post("admin", f"/api/line-requests/{lreq_id}/decide", {"approve": True}).status_code == 403

    assert org.c.delete(f"/api/line-requests/{lreq_id}", headers=org._h("a1")).status_code == 403
    assert org.c.delete(f"/api/line-requests/{lreq_id}", headers=org._h("lead_a")).status_code == 403
    assert org.ok(org.c.delete(f"/api/line-requests/{lreq_id}", headers=org._h("admin"))) == {"ok": True}
    assert org.ok(org.get("lead_a", "/api/line-requests")) == []
    assert org.ok(org.get("admin", manage)) == []

    # 2. 提交冲销任务：待复核可删，已生效不可单删（防止破坏结存）
    out = org.ok(org.post("a1", f"/api/lines/{line['id']}/consume", {
        "qty": 3, "dest": "D02", "photos": [org.photo("a1")],
    }))
    ev = next(e for e in out["events"] if e["etype"] == "CONSUME")
    rev1 = org.ok(org.post("keeper", "/api/reversals", {"event_id": ev["id"], "reason": "误发起测试"}))
    assert org.c.delete(f"/api/reversals/{rev1['id']}", headers=org._h("keeper")).status_code == 403
    assert org.ok(org.c.delete(f"/api/reversals/{rev1['id']}", headers=org._h("admin"))) == {"ok": True}
    assert org.ok(org.get("admin", "/api/reversals?status=PENDING")) == []

    # 重新发起并复核通过 → EFFECTIVE 冲销不可单独删除
    rev2 = org.ok(org.post("keeper", "/api/reversals", {"event_id": ev["id"], "reason": "正式冲销"}))
    org.ok(org.post("admin", f"/api/reversals/{rev2['id']}/decide", {"approve": True}))
    r_eff = org.c.delete(f"/api/reversals/{rev2['id']}", headers=org._h("admin"))
    assert r_eff.status_code == 400 and "已生效" in r_eff.json()["detail"]


def test_admin_delete_single_and_batch_todos(org, ref, monkeypatch):
    """管理员可物理删除任意待办与通知（含 OPEN / DONE、他人待办与企微原生待办脱钩销项）；非管理员 403。"""
    req = make_req(org, ref, who="a1")
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))

    all_todos = org.ok(org.get("admin", "/api/todos?scope=all"))
    a1_notice = next(t for t in all_todos if t["user_id"] == ref.user("a1") and t["is_notice"])
    keeper_issue = next(t for t in all_todos if t["user_id"] == ref.user("keeper") and t["kind"] == "ISSUE")

    # 非管理员无权单删或批删待办
    for who in ("a1", "keeper", "lead_a"):
        assert org.c.delete(f"/api/todos/{keeper_issue['id']}", headers=org._h(who)).status_code == 403
        assert org.post(who, "/api/todos/batch-delete", {"ids": [keeper_issue["id"]]}).status_code == 403

    # 构造一条指向 keeper_issue 的子级升级待办，并给 keeper_issue 绑上企微原生待办
    monkeypatch.setattr(settings, "wecom_corp_id", "ww_test")
    monkeypatch.setattr(settings, "wecom_agent_id", 1000001)
    monkeypatch.setattr(settings, "wecom_secret", "sec_test")
    head_id = ref.user("head")

    async def _prep():
        async with dbmod.SessionLocal() as db:
            t_parent = await db.get(Todo, keeper_issue["id"])
            t_parent.wecom_todo_id = "wx_todo_del_1"
            t_parent.wecom_todo_state = "OPEN"
            child = await add_todo(db, head_id, "ISSUE", "升级待办", "req", req["id"], level=2, parent_id=t_parent.id)
            await db.commit()
            return child.id

    child_todo_id = asyncio.run(_prep())

    # 1. 管理员单条物理删除他人 OPEN 业务待办
    assert org.ok(org.c.delete(f"/api/todos/{keeper_issue['id']}", headers=org._h("admin"))) == {"ok": True}

    async def _verify_single_deleted():
        async with dbmod.SessionLocal() as db:
            assert await db.get(Todo, keeper_issue["id"]) is None
            c = await db.get(Todo, child_todo_id)
            assert c is not None and c.parent_id is None

    asyncio.run(_verify_single_deleted())

    # 2. 将 a1 通知标为 DONE 后，管理员再批量物理删除（混合 OPEN 子待办 + DONE 通知）
    org.ok(org.post("admin", f"/api/todos/{a1_notice['id']}/read"))
    res_batch = org.ok(org.post("admin", "/api/todos/batch-delete", {"ids": [a1_notice["id"], child_todo_id]}))
    assert res_batch == {"deleted": 2}

    async def _verify_batch_deleted():
        async with dbmod.SessionLocal() as db:
            assert await db.get(Todo, a1_notice["id"]) is None
            assert await db.get(Todo, child_todo_id) is None

    asyncio.run(_verify_batch_deleted())

    # 空列表 400，不存在 404
    assert org.post("admin", "/api/todos/batch-delete", {"ids": []}).status_code == 400
    assert org.c.delete("/api/todos/999999", headers=org._h("admin")).status_code == 404

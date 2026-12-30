"""多物料申请绑定多张 ERP 订单、同物料分批跨单绑定、批量绑定/撤绑与开单队列查询测试。"""
import asyncio
from datetime import timedelta

from app import db as dbmod
from app.core import clock
from app.db.models import ErpDoc, ErpLine

from .helpers import erp_doc, make_req


def _pending_ids(org):
    rows = org.ok(org.get("keeper", "/api/requisitions?scope=issue&pending_only=true"))
    assert all(r["status"] == "APPROVED" and not r["issue_done"] for r in rows)
    return [r["id"] for r in rows]


def _make_multi_req(org, ref, items, who="a1", approver="lead_a", claim=True):
    req = make_req(
        org,
        ref,
        who=who,
        items=[{"material_id": ref.material(code), "qty": qty} for code, qty in items],
    )
    org.ok(org.post(approver, f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    if claim:
        org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    return org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))


def test_bind_requires_selected_quantity_on_every_row(org, ref):
    req = _make_multi_req(org, ref, [("M-CABLE", 10)])
    doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}] * 2)
    first, second = doc["lines"]
    item_id = req["items"][0]["id"]
    valid = {"req_item_id": item_id, "erp_line_id": first["id"], "expected_qty": first["qty"]}
    missing = {"req_item_id": item_id, "erp_line_id": second["id"]}
    for invalid in (missing, {**missing, "expected_qty": None}):
        assert org.post("keeper", "/api/erp/bind", invalid).status_code == 422
        assert org.post("keeper", "/api/erp/bind-batch", {"items": [valid, invalid]}).status_code == 422

    assert org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))["has_lines"] is False


def test_multi_material_req_binds_multiple_erp_orders_and_tracks_progress(org, ref):
    """一条多物料申请可绑定多张 ERP 领料单，且同一物料可跨多张 ERP 单分批补齐；
    申请输出包含逐项已开/待开进度、领用行关联 ERP 单据信息与按单汇总 bound_docs。"""
    req = _make_multi_req(org, ref, [("M-CABLE", 10), ("M-MPO", 5)])
    it_cable, it_mpo = req["items"]
    assert req["issue_done"] is False
    assert _pending_ids(org) == [req["id"]]
    assert (req["issued_item_count"], req["partial_item_count"], req["total_item_count"]) == (0, 0, 2)
    assert req["bound_docs"] == []
    assert (it_cable["issued_qty"], it_cable["remaining_qty"]) == ("0", "10")

    # ERP 单 1：只开了一部分光缆（6/10）和全部 MPO（5/5）
    doc1 = erp_doc(
        org,
        "LL",
        [
            {"material_code": "M-CABLE", "qty": 6, "unit_price": 2.5},
            {"material_code": "M-MPO", "qty": 5, "unit_price": 30},
        ],
        remark=req["no"],
    )
    # ERP 单 2：补开剩余光缆（4/10）
    doc2 = erp_doc(
        org,
        "LL",
        [{"material_code": "M-CABLE", "qty": 4, "unit_price": 2.5}],
        remark=req["no"],
    )

    # 先绑定单 1 的两行
    res1 = org.ok(org.post("keeper", "/api/erp/bind-batch", {
        "items": [
            {"req_item_id": it_cable["id"], "erp_line_id": doc1["lines"][0]["id"], "expected_qty": doc1["lines"][0]["qty"]},
            {"req_item_id": it_mpo["id"], "erp_line_id": doc1["lines"][1]["id"], "expected_qty": doc1["lines"][1]["qty"]},
        ]
    }))
    assert res1["count"] == 2

    mid = org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))
    assert mid["issue_done"] is False
    assert _pending_ids(org) == [req["id"]]
    assert (mid["issued_item_count"], mid["partial_item_count"], mid["unsigned_line_count"]) == (1, 1, 2)
    mid_cable, mid_mpo = mid["items"]
    assert (mid_cable["issued_qty"], mid_cable["remaining_qty"], mid_cable["issue_done"]) == ("6", "4", False)
    assert (mid_mpo["issued_qty"], mid_mpo["remaining_qty"], mid_mpo["issue_done"]) == ("5", "0", True)
    assert mid_cable["lines"][0]["erp_doc_no"] == doc1["no"]
    assert mid_cable["lines"][0]["erp_line_no"] == 1
    assert mid_cable["lines"][0]["qty"] == "6"
    assert len(mid["bound_docs"]) == 1 and mid["bound_docs"][0]["no"] == doc1["no"]
    assert mid["bound_docs"][0]["erp_line_count"] == 2
    # 待开单待办尚未关闭
    assert any(t["kind"] == "ISSUE" and t["ref_id"] == req["id"] for t in org.ok(org.get("keeper", "/api/todos")))

    # 再绑定单 2 补齐剩余 4 米光缆
    res2 = org.ok(org.post("keeper", "/api/erp/bind-batch", {
        "items": [{"req_item_id": it_cable["id"], "erp_line_id": doc2["lines"][0]["id"], "expected_qty": doc2["lines"][0]["qty"]}]
    }))
    assert res2["count"] == 1

    done = org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))
    assert done["issue_done"] is True
    assert (done["issued_item_count"], done["partial_item_count"], done["unsigned_line_count"]) == (2, 0, 3)
    assert _pending_ids(org) == []
    assert org.ok(org.get("keeper", "/api/requisitions?scope=issue"))[0]["id"] == req["id"]
    assert [d["no"] for d in done["bound_docs"]] == [doc1["no"], doc2["no"]]
    assert sorted((l["erp_doc_no"], l["qty"]) for l in done["items"][0]["lines"]) == [
        (doc1["no"], "6"),
        (doc2["no"], "4"),
    ]
    # 全部开齐后待开单待办自动关闭
    assert not any(t["kind"] == "ISSUE" and t["ref_id"] == req["id"] for t in org.ok(org.get("keeper", "/api/todos")))


def test_bind_batch_across_multiple_orders_in_one_call_and_atomic_rollback(org, ref):
    """一次 bind-batch 可同时把多张 ERP 单的行绑到同一物料，且任一行越界或重复时整批原子回滚。"""
    req = _make_multi_req(org, ref, [("M-CABLE", 10), ("M-MPO", 5)])
    it_cable, it_mpo = req["items"]

    d1 = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 6}])
    d2 = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])  # 6 + 5 = 11 > 10
    d3 = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 4}, {"material_code": "M-MPO", "qty": 5}])

    # 1. 空批次拒绝
    assert org.post("keeper", "/api/erp/bind-batch", {"items": []}).status_code == 400

    # 2. 重复 erp_line_id 拒绝
    r_dup = org.post("keeper", "/api/erp/bind-batch", {
        "items": [
            {"req_item_id": it_cable["id"], "erp_line_id": d1["lines"][0]["id"], "expected_qty": d1["lines"][0]["qty"]},
            {"req_item_id": it_cable["id"], "erp_line_id": d1["lines"][0]["id"], "expected_qty": d1["lines"][0]["qty"]},
        ]
    })
    assert r_dup.status_code == 400 and "重复" in r_dup.json()["detail"]

    # 3. 第二行超出剩余可开数量：整批回滚，第一行也不会残留绑定
    r_over = org.post("keeper", "/api/erp/bind-batch", {
        "items": [
            {"req_item_id": it_cable["id"], "erp_line_id": d1["lines"][0]["id"], "expected_qty": d1["lines"][0]["qty"]},
            {"req_item_id": it_cable["id"], "erp_line_id": d2["lines"][0]["id"], "expected_qty": d2["lines"][0]["qty"]},
        ]
    })
    assert r_over.status_code == 400 and "超过" in r_over.json()["detail"]
    after_fail = org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))
    assert after_fail["has_lines"] is False and after_fail["bound_docs"] == []

    # 4. 一次绑定两张单（d1 6米 + d3 4米光缆 + d3 5套MPO）全部成功
    ok_res = org.ok(org.post("keeper", "/api/erp/bind-batch", {
        "items": [
            {"req_item_id": it_cable["id"], "erp_line_id": d1["lines"][0]["id"], "expected_qty": d1["lines"][0]["qty"]},
            {"req_item_id": it_cable["id"], "erp_line_id": d3["lines"][0]["id"], "expected_qty": d3["lines"][0]["qty"]},
            {"req_item_id": it_mpo["id"], "erp_line_id": d3["lines"][1]["id"], "expected_qty": d3["lines"][1]["qty"]},
        ]
    }))
    assert ok_res["count"] == 3
    done = org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))
    assert done["issue_done"] is True
    assert [d["no"] for d in done["bound_docs"]] == [d1["no"], d3["no"]]


def test_unbind_batch_restores_progress_and_rolls_back_on_signed_line(org, ref):
    """批量撤绑支持整张单未签收行一次性撤绑并恢复待开进度；若包含已签收行则整批原子回滚。"""
    req = _make_multi_req(org, ref, [("M-CABLE", 10), ("M-MPO", 5)])
    it_cable, it_mpo = req["items"]
    d1 = erp_doc(
        org,
        "LL",
        [
            {"material_code": "M-CABLE", "qty": 10},
            {"material_code": "M-MPO", "qty": 5},
        ],
    )
    bound = org.ok(org.post("keeper", "/api/erp/bind-batch", {
        "items": [
            {"req_item_id": it_cable["id"], "erp_line_id": d1["lines"][0]["id"], "expected_qty": d1["lines"][0]["qty"]},
            {"req_item_id": it_mpo["id"], "erp_line_id": d1["lines"][1]["id"], "expected_qty": d1["lines"][1]["qty"]},
        ]
    }))
    l_cable, l_mpo = bound["lines"]

    # 使用人签收其中一行后，批量撤绑包含该行应整批回滚，未签收行也不能被删掉
    org.ok(org.post("a1", f"/api/lines/{l_cable['id']}/sign", {"photos": [org.photo("a1")]}))
    r_fail = org.post("keeper", "/api/erp/unbind-batch", {
        "line_ids": [l_mpo["id"], l_cable["id"]],
        "reason": "整单重绑",
    })
    assert r_fail.status_code == 400 and "已签收" in r_fail.json()["detail"]
    still = org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))
    assert still["issue_done"] is True and still["unsigned_line_count"] == 1
    assert _pending_ids(org) == []

    # 仅撤绑未签收行成功，申请重新变为未开齐并派回待开单待办
    ok_u = org.ok(org.post("keeper", "/api/erp/unbind-batch", {
        "line_ids": [l_mpo["id"]],
        "reason": "单据行错绑",
    }))
    assert ok_u["count"] == 1
    reopened = org.ok(org.get("keeper", f"/api/requisitions/{req['id']}"))
    assert reopened["issue_done"] is False
    assert _pending_ids(org) == [req["id"]]
    assert reopened["items"][1]["remaining_qty"] == "5"
    assert any(t["kind"] == "ISSUE" and t["ref_id"] == req["id"] for t in org.ok(org.get("keeper", "/api/todos")))


def test_cancelled_doc_rejects_new_batch_but_keeps_existing_binding(org, ref):
    req = _make_multi_req(org, ref, [("M-CABLE", 10)])
    item_id = req["items"][0]["id"]
    row = {"material_code": "M-CABLE", "qty": 2}
    doc = erp_doc(org, "AB", [row, row], remark=req["no"])
    valid = erp_doc(org, "LL", [row], remark=req["no"])
    original = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": item_id, "erp_line_id": doc["lines"][0]["id"], "expected_qty": doc["lines"][0]["qty"],
    }))
    # 选单后作废，已绑行保留，未绑行不再推荐，包含该行的整批提交应回滚。
    org.ok(org.post("keeper", f"/api/erp/docs/{doc['id']}/erp-status", {
        "erp_doc_status": "C", "erp_cancel_status": "B",
    }))
    sugs = org.ok(org.get("keeper", "/api/erp/suggestions"))
    assert [s["erp_doc_id"] for s in sugs] == [valid["id"]]
    resp = org.post("keeper", "/api/erp/bind-batch", {"items": [
        {"req_item_id": item_id, "erp_line_id": valid["lines"][0]["id"], "expected_qty": valid["lines"][0]["qty"]},
        {"req_item_id": item_id, "erp_line_id": doc["lines"][1]["id"], "expected_qty": doc["lines"][1]["qty"]},
    ]})
    assert resp.status_code == 400 and "已作废" in resp.json()["detail"]
    assert [line["id"] for line in org.ok(org.get("a1", "/api/lines"))] == [original["id"]]
    sign = org.post("a1", f"/api/lines/{original['id']}/sign", {"photos": [org.photo("a1")]})
    assert sign.status_code == 400 and "作废" in sign.json()["detail"]


def test_unbound_only_docs_filter_and_enriched_suggestions_and_zero_qty_guard(org, ref):
    """unbound_only=true 仅返回仍有未绑定正数行的 ERP 单；建议列表包含完整物料/申请/单据字段并跳过 0 数量行。"""
    req = _make_multi_req(org, ref, [("M-CABLE", 10), ("M-MPO", 5)])
    it_cable, it_mpo = req["items"]

    d_full = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 4}], remark=req["no"])
    d_part = erp_doc(
        org,
        "LL",
        [
            {"material_code": "M-CABLE", "qty": 6},
            {"material_code": "M-MPO", "qty": 5},
        ],
        remark=req["no"],
    )

    # 建议列表带完整上下文且支持多单
    sugs = org.ok(org.get("keeper", "/api/erp/suggestions"))
    assert len(sugs) == 3
    s0 = next(x for x in sugs if x["erp_line_id"] == d_full["lines"][0]["id"])
    assert s0["req_id"] == req["id"]
    assert s0["material_code"] == "M-CABLE"
    assert s0["req_qty"] == "10" and s0["remaining_qty"] == "10"
    assert s0["erp_doc_no"] == d_full["no"] and s0["erp_approved"] is True

    # 绑定 d_full 全部行 + d_part 第 1 行
    org.ok(org.post("keeper", "/api/erp/bind-batch", {
        "items": [
            {"req_item_id": it_cable["id"], "erp_line_id": d_full["lines"][0]["id"], "expected_qty": d_full["lines"][0]["qty"]},
            {"req_item_id": it_cable["id"], "erp_line_id": d_part["lines"][0]["id"], "expected_qty": d_part["lines"][0]["qty"]},
        ]
    }))

    # unbound_only=true：过滤掉已全部绑定的 d_full，保留仍有未绑行的 d_part
    unbound_docs = org.ok(org.get("keeper", "/api/erp/docs?doc_type=LL&unbound_only=true"))
    assert [d["no"] for d in unbound_docs] == [d_part["no"]]
    assert unbound_docs[0]["lines"][1]["spec"] == "母头"

    # 模拟金蝶删除行（数量置 0）：建议列表自动跳过，手工绑定拒绝
    zero_line_id = d_part["lines"][1]["id"]
    async def _zero_line():
        async with dbmod.SessionLocal() as db:
            ln = await db.get(ErpLine, zero_line_id)
            ln.qty = 0
            await db.commit()

    asyncio.run(_zero_line())

    assert org.ok(org.get("keeper", "/api/erp/suggestions")) == []
    assert org.ok(org.get("keeper", "/api/erp/docs?doc_type=LL&unbound_only=true")) == []
    r_zero = org.post("keeper", "/api/erp/bind", {
        "req_item_id": it_mpo["id"], "erp_line_id": zero_line_id, "expected_qty": d_part["lines"][1]["qty"],
    })
    assert r_zero.status_code == 400 and "数量为 0" in r_zero.json()["detail"]


def test_erp_docs_material_codes_pagination_and_beyond_300_cap(org, ref):
    """验证 /api/erp/docs 支持 material_codes 全库精确筛选（突破 300 条截断）、规格/项目搜索及分页。"""
    req = _make_multi_req(org, ref, [("M-CABLE", 10), ("M-MPO", 5)])
    it_cable, _ = req["items"]

    # 1. 老单据（M-MPO，带项目码）：稍后会被 305 张更新的 M-CABLE 单据挤到 300 名开外
    old_mpo = erp_doc(
        org,
        "AB",
        [{"material_code": "M-MPO", "qty": 3, "project_code": "PRJ-OLD-999"}],
        remark="历史老单",
    )

    # 2. 混合单据：M-CABLE 已被绑定，但 M-MPO 仍未绑
    mixed = erp_doc(
        org,
        "LL",
        [
            {"material_code": "M-CABLE", "qty": 4},
            {"material_code": "M-MPO", "qty": 2},
        ],
    )
    org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": it_cable["id"], "erp_line_id": mixed["lines"][0]["id"],
        "expected_qty": mixed["lines"][0]["qty"],
    }))

    # 3. 批量写入 305 张更新的 M-CABLE 未绑单，模拟线上超过 300 张未绑单的场景
    cable_mat_id = ref.material("M-CABLE")
    today = clock.today()

    async def _seed_many():
        async with dbmod.SessionLocal() as db:
            docs = [
                ErpDoc(
                    doc_type="LL",
                    no=f"LL-BULK-{i:04d}",
                    doc_date=today,
                    remark="批量模拟",
                    source="MANUAL",
                )
                for i in range(305)
            ]
            db.add_all(docs)
            await db.flush()
            db.add_all([
                ErpLine(doc_id=d.id, line_no=1, material_id=cable_mat_id, qty=1, unit_price=1)
                for d in docs
            ])
            await db.commit()

    asyncio.run(_seed_many())

    # 不带 material_codes 且不分页时仍维持 300 条上限保护
    capped = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&unbound_only=true"))
    assert len(capped) == 300
    assert old_mpo["no"] not in {d["no"] for d in capped}

    # 带 material_codes=M-MPO 时可穿透 300 条限制，精确找到历史老单和混合单
    mpo_docs = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&unbound_only=true&material_codes=M-MPO"))
    assert {d["no"] for d in mpo_docs} == {old_mpo["no"], mixed["no"]}

    # 带 material_codes=M-CABLE 时突破 300 条上限返回全部 305 张，且排除 M-CABLE 已绑定的 mixed 单
    cable_docs = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&unbound_only=true&material_codes=M-CABLE"))
    assert len(cable_docs) == 305
    assert mixed["no"] not in {d["no"] for d in cable_docs}

    # q 支持按项目编码与物料规格（母头）穿透 300 条限制搜索
    by_proj = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&unbound_only=true&q=PRJ-OLD-999&page=1&page_size=20"))
    assert by_proj["total"] == 1 and by_proj["items"][0]["no"] == old_mpo["no"]

    by_spec = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&unbound_only=true&q=母头&page=1&page_size=20"))
    assert by_spec["total"] == 2 and {d["no"] for d in by_spec["items"]} == {old_mpo["no"], mixed["no"]}

    # 分页模式返回准确总数（305 + old_mpo + mixed = 307）
    p1 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&unbound_only=true&page=1&page_size=200"))
    p2 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&unbound_only=true&page=2&page_size=200"))
    assert p1["total"] == 307 and len(p1["items"]) == 200
    assert p2["total"] == 307 and len(p2["items"]) == 107
    assert old_mpo["no"] in {d["no"] for d in p2["items"]}

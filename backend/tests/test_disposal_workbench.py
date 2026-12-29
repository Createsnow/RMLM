"""统一退库核销工作台测试：良品退库 + 报废退库统一匹配单退库单（其他入库单 TL）、批量实物收货确认、工作台态势汇总。"""
from datetime import datetime

import pytest

from app.core import clock

from .helpers import erp_doc, issue


def _reverse(org, event_id):
    rv = org.ok(org.post("keeper", "/api/reversals", {"event_id": event_id, "reason": "误登"}))
    org.ok(org.post("admin", f"/api/reversals/{rv['id']}/decide", {"approve": True}))


@pytest.mark.parametrize("manual", [False, True], ids=["automatic", "manual"])
def test_unified_return_and_scrap_allocation_against_single_tl(org, ref, manual):
    """良品退库与整件报废统一进入待退库核销池，可合在同一张金蝶退库单（TL）中多对多核销，冲销自动释放。"""
    p = org.photo("a1")
    ln = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/return", {"qty": 4}))
    # 整件报废不再强求箱号，且与良品退库同进 /api/returns/pending
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 4, "reason": "F01", "photos": [p],
    }))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 2, "reason": "F02", "box": "BOX-1", "photos": [p],
    }))

    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    assert len(pending) == 3
    assert {(it["etype"], it["return_kind"], it["return_kind_name"]) for it in pending} == {
        ("RETURN", "GOOD", "良品退库"), ("SCRAP", "SCRAP", "报废退库"),
    }
    # 按 kind 过滤
    assert len(org.ok(org.get("keeper", "/api/returns/pending?kind=GOOD"))) == 1
    assert len(org.ok(org.get("keeper", "/api/returns/pending?kind=SCRAP"))) == 2

    # 冲销其中 qty=2 的报废退库
    rev_target = next(it for it in pending if it["qty"] == "2")
    _reverse(org, rev_target["event_id"])
    pending2 = org.ok(org.get("keeper", "/api/returns/pending"))
    assert len(pending2) == 2

    # 一张金蝶退库单（TL，qty=8）一次核销良品退库 4 + 报废退库 4
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 8, "src_bill_no": ln["_doc"]["no"]}])
    if manual:
        res = org.ok(org.post("keeper", "/api/returns/allocate-manual", {
            "allocations": [
                {"event_id": it["event_id"], "erp_line_id": tl["lines"][0]["id"], "qty": it["rest"]}
                for it in pending2
            ],
        }))
    else:
        res = org.ok(org.post("keeper", "/api/returns/allocate", {
            "erp_doc_id": tl["id"],
            "event_ids": [it["event_id"] for it in pending2],
        }))
    assert res["allocations"] == 2
    assert {r["event_id"] for r in res["event_results"]} == {it["event_id"] for it in pending2}
    assert not res["leftover"]
    assert org.ok(org.get("keeper", "/api/returns/pending")) == []
    # 剩余未处置 2 米（因冲销退回结存）
    ln_after = org.ok(org.get("a1", f"/api/lines/{ln['id']}"))
    assert ln_after["balance"] == "2" and ln_after["return_pending"] == "0" and ln_after["scrap_pending"] == "0"


def test_receive_batch_atomic_validation_and_permissions(org, ref):
    """批量确认退库单实物收货：校验权限、单据类型（仅 TL）与金蝶审核态，且整批原子回滚。"""
    tl_ok = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2}], erp_doc_status="C")
    tl_ok2 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="C")
    tl_draft = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="A")
    ll_doc = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="C")

    assert org.post("a1", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"]]}).status_code == 403

    r = org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], tl_draft["id"]]})
    assert r.status_code == 400 and "审核" in r.json()["detail"]
    docs = {d["id"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_type=TL"))}
    assert docs[tl_ok["id"]]["received"] is False

    r2 = org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], ll_doc["id"]]})
    assert r2.status_code == 400

    res = org.ok(org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [tl_ok["id"], tl_ok2["id"]]}))
    assert res["count"] == 2 and all(d["received"] is True for d in res["docs"])


def test_disposal_summary_consistent_managed_vs_history_and_overdue(org, ref):
    """工作台态势汇总统一统计良品退库 + 报废退库、在管与历史源单退库单及超期预警。"""
    p = org.photo("a1")
    ln = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/return", {"qty": 3}))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 2, "reason": "F01", "photos": [p],
    }))
    org.ok(org.post("a1", f"/api/lines/{ln['id']}/scrap", {
        "mode": "WHOLE", "qty": 1, "reason": "F02", "photos": [p],
    }))

    erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 5, "src_bill_no": ln["_doc"]["no"]}])
    erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-HIST-9999"}])

    clock.set_now(datetime(2026, 11, 15, 9, 0))
    sm = org.ok(org.get("keeper", "/api/disposal/summary"))
    assert sm["return_pending_events"] == 3
    assert sm["return_good_events"] == 1
    assert sm["return_scrap_events"] == 2
    assert sm["return_overdue_events"] == 3
    assert sm["return_unalloc_docs"] == 1
    assert sm["return_pending_receive"] == 1
    assert sm["return_pending_receive_history"] == 1
    assert sm["pending_receive_managed"] == 1
    assert sm["pending_receive_history"] == 1
    assert sm["overdue_total"] == 3


def test_return_work_filters_before_pagination_and_keeps_history(org, ref):
    """合并待分摊与待收货；保留未审核及历史来源，已收且摊完的单据不占分页名额。"""
    url = "/api/erp/docs?biz_state=RETURN_WORK"
    line = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{line['id']}/return", {"qty": 3}))
    event = org.ok(org.get("keeper", "/api/returns/pending"))[0]
    cable = {"material_code": "M-CABLE", "src_bill_no": line["_doc"]["no"]}
    draft = erp_doc(org, "TL", [{**cable, "qty": 1}], erp_doc_status="A")
    history = erp_doc(org, "TL", [{**cable, "qty": 1, "src_bill_no": "QTCK-HIST-01"}])
    partial = erp_doc(org, "TL", [{**cable, "qty": 1}, {**cable, "qty": 1.001}])
    done = erp_doc(org, "TL", [{**cable, "qty": 1}])
    for doc in (done, partial):
        org.ok(org.post("keeper", "/api/returns/allocate", {
            "erp_doc_id": doc["id"], "event_ids": [event["event_id"]],
        }))
    org.ok(org.post("keeper", "/api/erp/docs/receive-batch", {"doc_ids": [done["id"], partial["id"]]}))

    assert org.get("a1", url).status_code == 403
    first = org.ok(org.get("keeper", url + "&page=1&page_size=2"))
    second = org.ok(org.get("keeper", url + "&page=2&page_size=2"))
    assert first["total"] == second["total"] == 3
    assert [d["id"] for d in first["items"]] == [partial["id"], history["id"]]
    assert first["items"][0]["unallocated_qty"] == "0.001"
    assert first["items"][1]["history_source_only"] is True
    assert [d["id"] for d in second["items"]] == [draft["id"]]
    managed = org.ok(org.get("keeper", url + "&exclude_history_src=true"))
    assert [d["id"] for d in managed] == [partial["id"], draft["id"]]


def test_return_work_receipt_approval_and_effective_reversal(org, ref):
    """摊完的单据只在有效且待收时出现，已收货后仅生效冲销可恢复待分摊余量。"""
    url = "/api/erp/docs?biz_state=RETURN_WORK&doc_type=TL"
    line = issue(org, ref)
    for qty in (0.1, 0.7):
        org.ok(org.post("a1", f"/api/lines/{line['id']}/return", {"qty": qty}))
    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    tl = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 0.8, "src_bill_no": line["_doc"]["no"]}])
    org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": tl["id"], "event_ids": [e["event_id"] for e in pending],
    }))
    assert [d["id"] for d in org.ok(org.get("keeper", url))] == [tl["id"]]

    status_url = f"/api/erp/docs/{tl['id']}/erp-status"
    org.ok(org.post("keeper", status_url, {"erp_doc_status": "C", "erp_cancel_status": "B"}))
    assert org.ok(org.get("keeper", url)) == []
    org.ok(org.post("keeper", status_url, {"erp_doc_status": "C"}))
    org.ok(org.post("keeper", f"/api/erp/docs/{tl['id']}/receive"))
    assert org.ok(org.get("keeper", url)) == []

    event = next(e for e in pending if e["qty"] == "0.1")
    reversal = org.ok(org.post("keeper", "/api/reversals", {"event_id": event["event_id"], "reason": "误登"}))
    assert org.ok(org.get("keeper", url)) == []
    org.ok(org.post("admin", f"/api/reversals/{reversal['id']}/decide", {"approve": True}))
    reopened = org.ok(org.get("keeper", url))
    assert [(d["id"], d["unallocated_qty"]) for d in reopened] == [(tl["id"], "0.1")]


def test_return_work_compact_and_history_scope_sql_pushdown(org, ref):
    """退库核销在管/历史源单下推筛选与 compact 轻量响应：准确区分 MANAGED/MIXED/NONE/HISTORY 及 API_REF 边界。"""
    import asyncio
    from app import db as dbmod
    from app.db.models import ErpDoc, HistoryLine

    line = issue(org, ref, qty=10)
    ll_no = line["_doc"]["no"]
    org.ok(org.post("a1", f"/api/lines/{line['id']}/return", {"qty": 4}))
    org.ok(org.post("a1", f"/api/lines/{line['id']}/return", {"qty": 2}))
    # 残料按损耗清零，不应出现在 /api/returns/pending
    p = org.photo("a1")
    org.ok(org.post("a1", f"/api/lines/{line['id']}/scrap", {"mode": "RESIDUE", "qty": 1, "photos": [p]}))
    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    assert len(pending) == 2

    # 1. 在管源单、无源单、混合源单、纯历史源单（含历史基线）、以及未绑定 API_REF 源单
    d_managed = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2, "src_bill_no": ll_no}])
    d_none = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1}])
    d_mixed = erp_doc(org, "TL", [
        {"material_code": "M-CABLE", "qty": 1, "src_bill_no": ll_no},
        {"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-OLD-MIX"},
    ])
    d_hist1 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-OLD-01"}])
    d_hist2 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-OLD-02"}])
    ll_api_ref = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])
    d_api_ref_hist = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": ll_api_ref["no"]}])
    # 历史源单被手工分摊后应转为在管，不再属于 HISTORY
    d_hist_alloc = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 3, "src_bill_no": "QTCK-OLD-ALLOC"}])
    org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": d_hist_alloc["id"],
        "event_ids": [pending[1]["event_id"]],
    }))
    # 核销完其中一条事件后，pending 仅剩 1 条
    assert [e["event_id"] for e in org.ok(org.get("keeper", "/api/returns/pending"))] == [pending[0]["event_id"]]

    admin_id = ref.user("admin")

    async def mark_ref_and_history():
        async with dbmod.SessionLocal() as db:
            ref_doc = await db.get(ErpDoc, ll_api_ref["id"])
            ref_doc.source = "API_REF"
            db.add(HistoryLine(
                batch="B1", row_no=1, doc_no="QTCK-OLD-01",
                project_code="PDJ001", project_source="ERP", imported_by=admin_id,
            ))
            await db.commit()

    asyncio.run(mark_ref_and_history())

    # 首屏在管查询（exclude_history_src=true&compact=true）
    managed_res = org.ok(org.get(
        "keeper",
        "/api/erp/docs?doc_type=TL&biz_state=RETURN_WORK&exclude_history_src=true&compact=true&page=1&page_size=50",
    ))
    expected_managed = {d_managed["id"], d_none["id"], d_mixed["id"], d_hist_alloc["id"]}
    assert managed_res["total"] == len(expected_managed)
    assert {d["id"] for d in managed_res["items"]} == expected_managed
    # compact 响应保留工作台所需字段且省略重字段 src_ledger_lines
    sample = next(d for d in managed_res["items"] if d["id"] == d_managed["id"])
    assert sample["src_scope"] == "MANAGED" and sample["history_source_only"] is False
    assert sample["unallocated_qty"] == "2" and "recon_state" not in sample
    assert "src_ledger_lines" not in sample["lines"][0] and sample["lines"][0]["src_line_no"] == 1

    # 历史源单分页按需查询（src_scope=HISTORY&compact=true）
    hist_p1 = org.ok(org.get(
        "keeper",
        "/api/erp/docs?doc_type=TL&biz_state=RETURN_WORK&src_scope=HISTORY&compact=true&page=1&page_size=2",
    ))
    hist_p2 = org.ok(org.get(
        "keeper",
        "/api/erp/docs?doc_type=TL&biz_state=RETURN_WORK&src_scope=HISTORY&compact=true&page=2&page_size=2",
    ))
    expected_hist = {d_hist1["id"], d_hist2["id"], d_api_ref_hist["id"]}
    assert hist_p1["total"] == hist_p2["total"] == len(expected_hist)
    assert {d["id"] for d in hist_p1["items"] + hist_p2["items"]} == expected_hist
    h1_out = next(d for d in hist_p1["items"] + hist_p2["items"] if d["id"] == d_hist1["id"])
    assert h1_out["history_source_only"] is True and h1_out["in_history_baseline"] is True

    # 互斥参数返回空
    conflict = org.ok(org.get(
        "keeper",
        "/api/erp/docs?doc_type=TL&biz_state=RETURN_WORK&exclude_history_src=true&src_scope=HISTORY&page=1&page_size=10",
    ))
    assert conflict["total"] == 0 and conflict["items"] == []

    # 待收货分页 + 关键字检索覆盖历史源单
    recv_q = org.ok(org.get(
        "keeper",
        "/api/erp/docs?doc_type=TL&biz_state=PENDING_RECEIVE&compact=true&q=QTCK-OLD-01&page=1&page_size=50",
    ))
    assert recv_q["total"] == 1 and recv_q["items"][0]["id"] == d_hist1["id"]


def test_pending_includes_requisition_and_manual_wire_allocation(org, ref):
    """待核销返回申请号元数据；显式手动连线支持多出对多退拆量、跨单标记、以及异料/超量/未审原子拦截。"""
    ln1 = issue(org, ref, qty=10, material="M-CABLE")
    ln2 = issue(org, ref, qty=6, material="M-CABLE")
    ln_other = issue(org, ref, qty=5, material="M-MPO")

    org.ok(org.post("a1", f"/api/lines/{ln1['id']}/return", {"qty": 10}))
    org.ok(org.post("a1", f"/api/lines/{ln2['id']}/return", {"qty": 6}))
    org.ok(org.post("a1", f"/api/lines/{ln_other['id']}/return", {"qty": 3}))

    pending = org.ok(org.get("keeper", "/api/returns/pending"))
    ev1 = next(it for it in pending if it["line_id"] == ln1["id"])
    ev2 = next(it for it in pending if it["line_id"] == ln2["id"])
    ev_other = next(it for it in pending if it["line_id"] == ln_other["id"])

    assert ev1["requisition_id"] == ln1["_req"]["id"]
    assert ev1["requisition_no"] == ln1["_req"]["no"]
    assert ev2["requisition_id"] == ln2["_req"]["id"]
    assert ev2["requisition_no"] == ln2["_req"]["no"]

    tl1 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 8, "src_bill_no": ln1["_doc"]["no"]}])
    tl2 = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 8, "src_bill_no": ln2["_doc"]["no"]}])
    tl_draft = erp_doc(
        org,
        "TL",
        [{"material_code": "M-CABLE", "qty": 4, "src_bill_no": ln1["_doc"]["no"]}],
        erp_doc_status="A",
    )

    tl1_ln = tl1["lines"][0]["id"]
    tl2_ln = tl2["lines"][0]["id"]
    draft_ln = tl_draft["lines"][0]["id"]

    # 1. 无权限拦截
    assert org.post("a1", "/api/returns/allocate-manual", {
        "allocations": [{"event_id": ev1["event_id"], "erp_line_id": tl1_ln, "qty": 2}],
    }).status_code == 403

    # 2. 异料硬拦截（整批原子回滚，不写入前面合法项）
    r_mat = org.post("keeper", "/api/returns/allocate-manual", {
        "allocations": [
            {"event_id": ev1["event_id"], "erp_line_id": tl1_ln, "qty": 2},
            {"event_id": ev_other["event_id"], "erp_line_id": tl2_ln, "qty": 1},
        ],
    })
    assert r_mat.status_code == 400 and "物料编码不一致" in r_mat.json()["detail"]

    # 3. 金蝶未审核硬拦截
    r_draft = org.post("keeper", "/api/returns/allocate-manual", {
        "allocations": [{"event_id": ev1["event_id"], "erp_line_id": draft_ln, "qty": 2}],
    })
    assert r_draft.status_code == 400 and "审核" in r_draft.json()["detail"]

    # 4. 超量硬拦截（合并汇总超过单行余量 8）
    r_over = org.post("keeper", "/api/returns/allocate-manual", {
        "allocations": [
            {"event_id": ev1["event_id"], "erp_line_id": tl1_ln, "qty": 5},
            {"event_id": ev2["event_id"], "erp_line_id": tl1_ln, "qty": 4},
        ],
    })
    assert r_over.status_code == 400 and "余量不足" in r_over.json()["detail"]

    # 确认以上拦截全部零写入
    pending_still = org.ok(org.get("keeper", "/api/returns/pending"))
    assert next(it for it in pending_still if it["event_id"] == ev1["event_id"])["rest"] == "10"

    # 5. 合法手动连线：一次跨 2 张退库单拆量，其中 ev1 跨源单连 2 到 tl2，ev2 同源连 6 到 tl2
    res = org.ok(org.post("keeper", "/api/returns/allocate-manual", {
        "allocations": [
            {"event_id": ev1["event_id"], "erp_line_id": tl1_ln, "qty": 8},
            {"event_id": ev1["event_id"], "erp_line_id": tl2_ln, "qty": 2},
            {"event_id": ev2["event_id"], "erp_line_id": tl2_ln, "qty": 6},
        ],
    }))
    assert res["allocations"] == 3
    assert res["cross_doc"] is True
    assert res["source_matched"] == 2
    assert len(res["doc_results"]) == 2
    by_doc = {d["erp_doc_id"]: d for d in res["doc_results"]}
    assert by_doc[tl1["id"]]["cross_doc"] is False and by_doc[tl1["id"]]["leftover"] == []
    assert by_doc[tl2["id"]]["cross_doc"] is True and by_doc[tl2["id"]]["leftover"] == []

    # ev1 与 ev2 全部核平，待核销仅剩 ev_other
    remaining = org.ok(org.get("keeper", "/api/returns/pending"))
    assert [it["event_id"] for it in remaining] == [ev_other["event_id"]]

"""单页签「金蝶单据」统一查询、按类型汇总与业务进度筛选接口测试。"""
import asyncio

from app import db as dbmod
from app.db.models import ErpDoc

from .helpers import erp_doc, issue


def test_unbound_queue_filters_before_counting_and_paging(org, ref):
    issue(org, ref)
    lines = [{"material_code": "M-CABLE", "qty": 1}]
    approved = erp_doc(org, "LL", lines)
    draft = erp_doc(org, "AB", lines, erp_doc_status="A")
    unknown = erp_doc(org, "LL", lines)
    cancelled = erp_doc(org, "LL", lines, erp_cancel_status="B")
    erp_doc(org, "TL", lines)

    async def clear_status():
        async with dbmod.SessionLocal() as db:
            doc = await db.get(ErpDoc, unknown["id"])
            doc.erp_doc_status = doc.erp_cancel_status = None
            await db.commit()

    asyncio.run(clear_status())
    url = "/api/erp/docs?doc_types=LL,AB&unbound_only=true&page=1"
    mirror = org.ok(org.get("keeper", url))
    assert mirror["total"] == 4 and mirror["items"][0]["no"] == cancelled["no"]

    queue = url + "&exclude_cancelled=true"
    first = org.ok(org.get("keeper", queue + "&page_size=1"))
    assert first["total"] == 3 and first["items"][0]["no"] == unknown["no"]
    audited = org.ok(org.get("keeper", queue + "&erp_approved=1"))
    assert [d["no"] for d in audited["items"]] == [approved["no"]]
    pending = org.ok(org.get("keeper", queue + "&erp_approved=0"))
    assert {d["no"] for d in pending["items"]} == {draft["no"], unknown["no"]}
    exact = org.ok(org.get("keeper", queue + "&exact_no=" + cancelled["no"]))
    assert exact["total"] == 0


def test_erp_exact_number_excludes_related_docs_and_keeps_history(org, ref):
    line = issue(org, ref, qty=10)
    no = line["_doc"]["no"]
    returned = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2, "src_bill_no": no}])
    draft = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 1}], erp_doc_status="A", remark=no)
    cancelled = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 1}], erp_cancel_status="B")

    fuzzy = org.ok(org.get("keeper", f"/api/erp/docs?q={no}"))
    assert {d["no"] for d in fuzzy} == {no, returned["no"], draft["no"]}
    by_no = org.ok(org.get("keeper", f"/api/erp/docs?no_contains={no[1:].lower()}&page=1&page_size=1"))
    assert by_no["total"] == 1 and by_no["items"][0]["no"] == no
    for target in (no, draft["no"], cancelled["no"]):
        exact = org.ok(org.get("keeper", f"/api/erp/docs?exact_no={target}&page=1"))
        assert exact["total"] == 1
        doc = exact["items"][0]
        assert doc["no"] == target
        if target == no:
            detail = doc["lines"][0]
            assert detail["bound_line"] == line["code"]
            assert detail["bound_lines"] == [
                {"id": line["id"], "code": line["code"], "requisition_id": line["requisition_id"]}
            ]


def test_erp_docs_single_tab_summary_biz_state_and_material_search(org, ref):
    """校验单页签总表所需的 by_type 汇总（LL/AB/TL）、biz_state 业务进度筛选、物料关键词搜索及单据进度字段。"""
    ln = issue(org, ref, qty=10)
    ll_bound_no = ln["_doc"]["no"]

    # 未绑定的领料单（不同物料 M-MPO，方便验证物料关键词检索）
    ll_unbound = erp_doc(org, "LL", [{"material_code": "M-MPO", "qty": 4}])
    # 在管退库单（未核销、未收货）
    tl_open = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 3, "src_bill_no": ll_bound_no}])
    # 在管退库单（已收实物、未核销）
    tl_recv = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 2, "src_bill_no": ll_bound_no}])
    org.ok(org.post("keeper", f"/api/erp/docs/{tl_recv['id']}/receive"))
    # 历史源单退库单（免核销，不计入 UNALLOC，但可待收实物）
    tl_hist = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-HIST-001"}])

    # 只核对已绑定主单上的未核销退库。未绑出库依旧可查、可配单。
    stats = org.ok(org.post("keeper", "/api/recon/run"))
    assert stats["checked"] == stats["issues"] == 1

    # 1. summary 返回 LL / AB / TL 精确计数
    sm = org.ok(org.get("keeper", "/api/erp/docs/summary"))
    assert sm["total"] == 5
    assert sm["issue"] == 2
    assert sm["return"] == 3
    assert sm["by_type"] == {"LL": 2, "AB": 0, "TL": 3}

    # 2. 单页签全量分页查询包含全部类型并附带单据级进度与对账状态字段
    all_page = org.ok(org.get("keeper", "/api/erp/docs?page=1&page_size=50"))
    assert all_page["total"] == 5
    by_no = {d["no"]: d for d in all_page["items"]}
    assert by_no[ll_bound_no]["bound_line_count"] == 1
    assert by_no[ll_unbound["no"]]["bound_line_count"] == 0
    assert by_no[tl_open["no"]]["unallocated_qty"] == "3"
    assert by_no[tl_open["no"]]["allocated_qty"] == "0"
    assert by_no[ll_bound_no]["recon_in_scope"] is True
    assert by_no[ll_bound_no]["recon_check_status"] == "UNALLOCATED"
    for no in (ll_unbound["no"], tl_open["no"], tl_recv["no"], tl_hist["no"]):
        assert by_no[no]["recon_in_scope"] is False
        assert by_no[no]["recon_check_status"] is None
        assert by_no[no]["open_diff_count"] == 0

    # 3. 关键词搜索支持物料编码与物料名称
    by_mat_code = org.ok(org.get("keeper", "/api/erp/docs?q=M-MPO&page=1&page_size=50"))
    assert {d["no"] for d in by_mat_code["items"]} == {ll_unbound["no"]}
    by_mat_name = org.ok(org.get("keeper", "/api/erp/docs?q=散件&page=1&page_size=50"))
    assert {d["no"] for d in by_mat_name["items"]} == {ll_unbound["no"]}

    # 4. biz_state 业务进度筛选准确
    unbound = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNBOUND&page=1&page_size=50"))
    assert {d["no"] for d in unbound["items"]} == {ll_unbound["no"]}

    unalloc = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNALLOC&page=1&page_size=50"))
    assert {d["no"] for d in unalloc["items"]} == {tl_open["no"], tl_recv["no"]}
    assert unalloc["total"] == 2

    pending_recv = org.ok(org.get("keeper", "/api/erp/docs?biz_state=PENDING_RECEIVE&page=1&page_size=50"))
    assert {d["no"] for d in pending_recv["items"]} == {tl_open["no"], tl_hist["no"]}

    has_diff = org.ok(org.get("keeper", "/api/erp/docs?biz_state=HAS_DIFF&page=1&page_size=50"))
    assert has_diff["total"] == 1
    assert {d["no"] for d in has_diff["items"]} == {ll_bound_no}

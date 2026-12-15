"""单页签「金蝶单据」统一查询、按类型汇总与业务进度筛选接口测试。"""
from .helpers import erp_doc, issue


def test_erp_docs_single_tab_summary_biz_state_and_material_search(org, ref):
    """校验单页签总表所需的 by_type 汇总、biz_state 业务进度筛选、物料关键词搜索及单据进度字段。"""
    ln = issue(org, ref, qty=10)
    ll_bound_no = ln["_doc"]["no"]

    # 未绑定的领料单（使用不同物料 M-MPO，方便验证物料关键词检索）
    ll_unbound = erp_doc(org, "LL", [{"material_code": "M-MPO", "qty": 4}])
    # 在管退料单（未核销、未收货、未过账）
    tl_open = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 3, "src_bill_no": ll_bound_no}])
    # 在管报废单（已收实物、未核销）
    bf_recv = erp_doc(org, "BF", [{"material_code": "M-CABLE", "qty": 2, "src_bill_no": ll_bound_no}])
    org.ok(org.post("keeper", f"/api/erp/docs/{bf_recv['id']}/receive"))
    # 历史源单退料单（免核销，不计入 UNALLOC，但可待收实物）
    tl_hist = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 1, "src_bill_no": "QTCK-HIST-001"}])
    # 调整单 TZ
    tz_doc = erp_doc(
        org,
        "TZ",
        [{"material_code": "M-MPO", "qty": -1, "ref_line_no": 1}],
        ref_doc_no=ll_unbound["no"],
    )

    # 将已绑领料单标记过账，供 POSTED / UNPOSTED 对比
    org.ok(org.post("keeper", f"/api/erp/docs/{ln['_doc']['id']}/posted?posted=true"))
    # 运行对账，产生未绑领料单与未核销退废单差异
    org.ok(org.post("keeper", "/api/recon/run"))

    # 1. summary 返回各类型精确计数（兼容既有字段）
    sm = org.ok(org.get("keeper", "/api/erp/docs/summary"))
    assert sm["total"] == 6
    assert sm["issue"] == 2
    assert sm["return"] == 3
    assert sm["adjust"] == 1
    assert sm["by_type"] == {"LL": 2, "AB": 0, "TL": 2, "BF": 1, "TZ": 1}

    # 2. 单页签全量分页查询包含全部类型并附带单据级进度字段
    all_page = org.ok(org.get("keeper", "/api/erp/docs?page=1&page_size=50"))
    assert all_page["total"] == 6
    by_no = {d["no"]: d for d in all_page["items"]}
    assert by_no[ll_bound_no]["bound_line_count"] == 1
    assert by_no[ll_unbound["no"]]["bound_line_count"] == 0
    assert by_no[tl_open["no"]]["unallocated_qty"] == "3"
    assert by_no[tl_open["no"]]["allocated_qty"] == "0"
    assert by_no[tz_doc["no"]]["ref_doc_no"] == ll_unbound["no"]

    # 3. 关键词搜索支持物料编码、物料名称与调整单原单号
    by_mat_code = org.ok(org.get("keeper", "/api/erp/docs?q=M-MPO&page=1&page_size=50"))
    assert {d["no"] for d in by_mat_code["items"]} == {ll_unbound["no"], tz_doc["no"]}
    by_mat_name = org.ok(org.get("keeper", "/api/erp/docs?q=散件&page=1&page_size=50"))
    assert {d["no"] for d in by_mat_name["items"]} == {ll_unbound["no"], tz_doc["no"]}

    # 4. biz_state 业务进度筛选准确
    unbound = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNBOUND&page=1&page_size=50"))
    assert {d["no"] for d in unbound["items"]} == {ll_unbound["no"]}

    unalloc = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNALLOC&page=1&page_size=50"))
    assert {d["no"] for d in unalloc["items"]} == {tl_open["no"], bf_recv["no"]}
    assert unalloc["total"] == 2

    pending_recv = org.ok(org.get("keeper", "/api/erp/docs?biz_state=PENDING_RECEIVE&page=1&page_size=50"))
    assert {d["no"] for d in pending_recv["items"]} == {tl_open["no"], tl_hist["no"]}

    posted = org.ok(org.get("keeper", "/api/erp/docs?biz_state=POSTED&page=1&page_size=50"))
    assert {d["no"] for d in posted["items"]} == {ll_bound_no}

    unposted = org.ok(org.get("keeper", "/api/erp/docs?biz_state=UNPOSTED&page=1&page_size=50"))
    assert {d["no"] for d in unposted["items"]} == {ll_unbound["no"], tl_open["no"], bf_recv["no"], tl_hist["no"]}

    has_diff = org.ok(org.get("keeper", "/api/erp/docs?biz_state=HAS_DIFF&page=1&page_size=50"))
    assert ll_unbound["no"] in {d["no"] for d in has_diff["items"]}
    assert tl_open["no"] in {d["no"] for d in has_diff["items"]}

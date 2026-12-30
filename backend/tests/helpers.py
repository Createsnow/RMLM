from datetime import timedelta
from unittest.mock import create_autospec

from app.core import clock
from app.platform.k3cloud import K3CloudReader

_doc_seq = [0]


def make_req(api, ref, who="a1", material="M-CABLE", qty=10, **kw):
    body = {
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "压接可靠性验证",
        "expected_return": (clock.today() + timedelta(days=30)).isoformat(),
        "items": [{"material_id": ref.material(material), "qty": qty}],
    }
    body.update(kw)
    return api.ok(api.post(who, "/api/requisitions", body))


def fake_doc_reader():
    """复用金蝶异步接口签名，默认各类查询都没有结果。"""
    reader = create_autospec(K3CloudReader, instance=True, spec_set=True)
    reader.__aenter__.return_value = reader
    reader.fetch_docs.return_value = []
    reader.fetch_in_docs_with_sources.return_value = ([], [])
    reader.fetch_docs_by_bill_nos.return_value = ([], [])
    reader.fetch_docs_by_nos.return_value = []
    reader.fetch_materials_by_codes.return_value = []
    reader.fetch_doc.return_value = None
    return reader


def erp_doc(
    api,
    doc_type,
    lines,
    erp_doc_status="C",
    erp_cancel_status="A",
    remark=None,
    who="keeper",
    doc_date=None,
):
    _doc_seq[0] += 1
    no = f"{doc_type}-T{_doc_seq[0]:05d}"
    body = {
        "no": no,
        "doc_type": doc_type,
        "doc_date": (doc_date or clock.today()).isoformat(),
        "erp_doc_status": erp_doc_status,
        "erp_cancel_status": erp_cancel_status,
        "remark": remark,
        "lines": [{"line_no": i + 1, **ln} for i, ln in enumerate(lines)],
    }
    return api.ok(api.post(who, "/api/erp/docs", body))


def close_recon_doc(api, doc_no, who="fin", note=None):
    """按单据号找到对账记录并由关账复核员执行逐单关账。"""
    docs = api.ok(api.get(who, "/api/recon/docs"))
    rec = next(d for d in docs if d["erp_doc_no"] == doc_no)
    return api.ok(api.post(who, f"/api/recon/docs/{rec['id']}/close", {"note": note}))


def close_all_recon_docs(api, period="", who="fin"):
    """将指定账期（或全部）未关账单据批量由关账复核员逐单关账。"""
    q = f"?period={period}" if period else ""
    docs = [d for d in api.ok(api.get(who, f"/api/recon/docs{q}")) if d["state"] != "CLOSED"]
    if not docs:
        return {"ok": True, "count": 0}
    return api.ok(api.post(who, "/api/recon/docs/close-batch", {"ids": [d["id"] for d in docs]}))


def issue(api, ref, who="a1", approver="lead_a", keeper="keeper", material="M-CABLE", qty=10, sign=True, **kw):
    """申请 → 直属上级审核 → 领料对账员接单、开金蝶单并绑定 → 使用人签收。返回行详情。"""
    req = make_req(api, ref, who=who, material=material, qty=qty, **kw)
    api.ok(api.post(approver, f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    api.ok(api.post(keeper, f"/api/requisitions/{req['id']}/issue-claim"))
    doc = erp_doc(api, "LL", [{"material_code": material, "qty": qty, "unit_price": 2.5}], remark=req["no"], who=keeper)
    line = api.ok(api.post(keeper, "/api/erp/bind",
                           {"req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"], "expected_qty": doc["lines"][0]["qty"]}))
    if sign:
        line = api.ok(api.post(who, f"/api/lines/{line['id']}/sign", {"photos": [api.photo(who)]}))
    line["_req"] = req
    line["_doc"] = doc
    return line

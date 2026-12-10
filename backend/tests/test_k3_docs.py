"""金蝶单据接入：研发领料（其他出库单中"研发测试其他出库单""客供领料其他出库单"类型）批量增量拉取；退料 / 报废单按单号取回。

金蝶不真正连接：用 httpx.MockTransport 模拟 WebAPI，返回列与《其他出库单》《其他入库单》文档里的全查格式一致。
"""
import json
from datetime import date, datetime

import httpx
import pytest

from app.core import clock
from app.core.config import settings
from app.modules.erp.services import doc_sync
from app.platform import k3cloud

from .helpers import issue, make_req


def _transport(by_form, seen):
    """by_form: {表单: [行…]}，按 StartRow / Limit 分页返回。"""
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "LoginByAppSecret" in request.url.path:
            return httpx.Response(200, json={"LoginResultType": 1, "KDSVCSessionId": "sid-1"})
        q = json.loads(body["parameters"][0])
        seen.append(q)
        rows = by_form.get(q["FormId"], [])
        if "FBillNo='" in q["FilterString"]:
            no = q["FilterString"].split("FBillNo='")[1].split("'")[0]
            rows = [r for r in rows if r[0] == no]
        return httpx.Response(200, json=rows[q["StartRow"]:q["StartRow"] + q["Limit"]])
    return httpx.MockTransport(handler)


def _out(no, seq, mat, base_qty, status="C", cancel="A", note="REQ-20261102-0001", price=0.0, proj=" ", head_proj=" ",
         modified="2026-11-20T10:00:00.123", bill_type="研发测试其他出库单"):
    # 列顺序 = DOC_FIELDS[STK_MisDelivery]
    return [no, "2026-11-13T00:00:00", status, cancel, note, head_proj, modified, bill_type,
            1000 + seq, seq, mat, base_qty, price, proj]


def _in(no, seq, mat, base_qty, status="C"):
    # 列顺序 = DOC_FIELDS[STK_MISCELLANEOUS]
    return [no, "2026-11-20T00:00:00", status, "A", "研发退料", "2026-11-20T11:00:00", "标准其他入库单",
            2000 + seq, seq, mat, base_qty, 0.0, " "]


def _reader(by_form, seen):
    client = k3cloud.K3Client("http://k3.test/k3cloud/", "acct", "user", "app", "secret",
                              transport=_transport(by_form, seen))
    return k3cloud.K3CloudReader(client, use_org="100")


def test_fetch_ll_filters_rd_bill_type_merges_pages_and_maps_fields():
    seen = []
    rows = [_out("QTCK-ADT-26110001", 1, "M-CABLE", 80.0, price=2.5, proj="PDJ001"),
            _out("QTCK-ADT-26110001", 2, "M-MPO", 5.0, head_proj="PDJ002"),
            _out("QTCK-ADT-26110002", 1, "M-CABLE", 3.0, status="A"),
            _out("QTCK-ADT-26110003", 1, "M-CABLE", 1.0, status="D"),
            _out("QTCK-ADT-26110004", 1, "M-CABLE", 2.0, status="C", cancel="B")]
    reader = _reader({"STK_MisDelivery": rows}, seen)
    reader.client.query = (lambda q: lambda *a, **k: q(*a, **{**k, "page_size": 2}))(reader.client.query)
    docs = reader.fetch_docs(datetime(2026, 11, 1))
    f = seen[0]["FilterString"]
    # 不限金蝶单据状态（暂存/创建/审核中/已审核/重新审核及作废均拉取）
    assert "FDocumentStatus" not in f and "FStockOrgId.FNumber='100'" in f
    # 研发测试、客供领料两类其他出库单都属于研发物料管控
    assert "FBillTypeID.FName IN ('研发测试其他出库单','客供领料其他出库单')" in f and "FModifyDate>='2026-11-01 00:00:00'" in f
    assert seen[0]["OrderString"] == "FBillNo ASC, FEntity_FEntryId ASC"
    assert [q["StartRow"] for q in seen] == [0, 2, 4]  # 第一张单的两行跨页也要合并成一张
    assert [d["no"] for d in docs] == [
        "QTCK-ADT-26110001", "QTCK-ADT-26110002", "QTCK-ADT-26110003", "QTCK-ADT-26110004"
    ]
    d1 = docs[0]
    # 拉取时绝不自动标记 posted=True，原样保留金蝶单据状态/作废状态/单据类型/修改时间
    assert (d1["doc_type"], d1["doc_date"], d1["posted"], d1["remark"]) == ("LL", date(2026, 11, 13), False,
                                                                          "REQ-20261102-0001")
    assert d1["erp_doc_status"] == "C" and d1["erp_cancel_status"] == "A"
    assert d1["erp_bill_type"] == "研发测试其他出库单"
    assert d1["erp_modified_at"] == datetime(2026, 11, 20, 10, 0, 0, 123000)
    assert d1["modified_at"] == datetime(2026, 11, 20, 10, 0, 0, 123000)
    assert d1["lines"] == [
        {"line_no": 1, "material_code": "M-CABLE", "qty": 80.0, "unit_price": 2.5, "project_code": "PDJ001",
         "ref_line_no": None},
        {"line_no": 2, "material_code": "M-MPO", "qty": 5.0, "unit_price": None, "project_code": "PDJ002",
         "ref_line_no": None}]
    assert all(d["posted"] is False for d in docs)
    assert docs[1]["erp_doc_status"] == "A"
    assert docs[2]["erp_doc_status"] == "D"
    assert docs[3]["erp_doc_status"] == "C" and docs[3]["erp_cancel_status"] == "B"


def test_fetch_doc_by_number_picks_form_by_prefix():
    seen = []
    reader = _reader({"STK_MISCELLANEOUS": [_in("QTRK2611000001", 1, "M-CABLE", 4.0)],
                      "STK_MisDelivery": [_out("XX-1", 1, "M-CABLE", -2.0)]}, seen)
    d = reader.fetch_doc("QTRK2611000001", "TL")
    assert seen[0]["FormId"] == "STK_MISCELLANEOUS" and "FBillNo='QTRK2611000001'" in seen[0]["FilterString"]
    assert "FDocumentStatus" not in seen[0]["FilterString"]
    assert "FBillTypeID" not in seen[0]["FilterString"]  # 退料 / 报废单不限单据类型
    assert (d["doc_type"], d["posted"], d["erp_doc_status"], d["erp_cancel_status"], d["lines"][0]["qty"]) == (
        "TL", False, "C", "A", 4.0
    )
    assert d["erp_bill_type"] == "标准其他入库单"
    # 单号认不出前缀：两张表单都查；退货方向的负数量取绝对值
    seen.clear()
    d = reader.fetch_doc("XX-1", "BF")
    assert [q["FormId"] for q in seen] == ["STK_MISCELLANEOUS", "STK_MisDelivery"]
    assert d["lines"][0]["qty"] == 2.0
    assert reader.fetch_doc("QTRK-NOPE", "TL") is None


class FakeReader:
    def __init__(self, docs):
        self.docs = docs

    def fetch_doc(self, no, doc_type):
        d = self.docs.get(no)
        return {**d, "doc_type": doc_type} if d else None


@pytest.fixture
def k3(monkeypatch):
    for k in ("k3_server_url", "k3_acct_id", "k3_username", "k3_app_id", "k3_app_secret"):
        monkeypatch.setattr(settings, k, "x")
    docs = {}
    monkeypatch.setattr(doc_sync, "make_reader", lambda: FakeReader(docs))
    return docs


def _tl(no, qty, erp_doc_status="C", erp_cancel_status="A"):
    return {"no": no, "doc_date": clock.today(), "posted": False,
            "erp_doc_status": erp_doc_status, "erp_cancel_status": erp_cancel_status,
            "erp_bill_type": "标准其他入库单", "remark": "研发退料", "ref_doc_no": None,
            "modified_at": None, "lines": [{"line_no": 1, "material_code": "M-CABLE", "qty": qty,
                                            "unit_price": None, "project_code": None, "ref_line_no": None}]}


def test_keeper_fetches_return_doc_by_number_then_allocates(org, ref, k3):
    line = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{line['id']}/return", {"qty": 4}))
    ev = [e for e in org.ok(org.get("a1", f"/api/lines/{line['id']}"))["events"] if e["etype"] == "RETURN"][0]
    r = org.post("keeper", "/api/erp/docs/fetch", {"no": "QTRK2611000009", "doc_type": "TL"})
    assert r.status_code == 400 and "查不到" in r.json()["detail"]
    assert org.post("a1", "/api/erp/docs/fetch", {"no": "QTRK1", "doc_type": "TL"}).status_code == 403
    k3["QTRK2611000009"] = _tl("QTRK2611000009", 4, erp_doc_status="A")
    doc = org.ok(org.post("keeper", "/api/erp/docs/fetch", {"no": "QTRK2611000009", "doc_type": "TL"}))
    assert doc["doc_type"] == "TL" and doc["source"] == "API" and not doc["posted"] and not doc["erp_approved"]
    r = org.post("keeper", "/api/returns/allocate", {"erp_doc_id": doc["id"], "event_ids": [ev["id"]]})
    assert r.status_code == 400 and "审核" in r.json()["detail"]
    # 金蝶审核后再取一次：同步后 posted 仍为 False（待对账确认），但 erp_approved=True 可直接分摊
    k3["QTRK2611000009"] = _tl("QTRK2611000009", 4, erp_doc_status="C")
    doc2 = org.ok(org.post("keeper", "/api/erp/docs/fetch", {"no": "QTRK2611000009", "doc_type": "TL"}))
    assert doc2["id"] == doc["id"] and doc2["posted"] is False and doc2["erp_approved"] is True
    org.ok(org.post("keeper", "/api/returns/allocate", {"erp_doc_id": doc["id"], "event_ids": [ev["id"]]}))
    assert org.ok(org.get("a1", f"/api/lines/{line['id']}"))["returned"] == "4"
    # 同一单号不能再按报废单取
    r = org.post("keeper", "/api/erp/docs/fetch", {"no": "QTRK2611000009", "doc_type": "BF"})
    assert r.status_code == 400 and "其他类型" in r.json()["detail"]


def test_fetch_requires_k3_config(org):
    r = org.post("keeper", "/api/erp/docs/fetch", {"no": "QTRK1", "doc_type": "TL"})
    assert r.status_code == 400 and "未配置金蝶" in r.json()["detail"]


def test_pulled_ll_with_req_no_creates_line(org, ref, monkeypatch):
    """端到端：金蝶其他出库单（研发类型）→ 单据镜像 → 按备注申请号自动生成领用行。"""
    req = make_req(org, ref, qty=80)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    seen = []
    reader = _reader({"STK_MisDelivery": [_out("QTCK-ADT-26110001", 1, "M-CABLE", 80.0, note=f"工程验证 {req['no']}",
                                                modified="2026-11-02T08:00:00")]}, seen)
    from app import db as dbmod

    with dbmod.SessionLocal() as db:
        stats = doc_sync.sync_docs(db, reader=reader)
        db.commit()
    assert (stats["created"], stats["auto_bound"]) == (1, 1)
    lines = org.ok(org.get("a1", "/api/lines"))
    assert lines[0]["erp_doc_no"] == "QTCK-ADT-26110001" and lines[0]["status"] == "S0"


def test_default_bill_types_include_customer_supplied():
    assert settings.k3_ll_bill_types == ["研发测试其他出库单", "客供领料其他出库单"]


def test_pulled_customer_supplied_ll_creates_line(org, ref):
    """客供领料其他出库单同样是研发领料：拉回后按备注申请号自动生成领用行，走同一套签收、对账。"""
    req = make_req(org, ref, qty=5, material="M-MPO")
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    seen = []
    reader = _reader({"STK_MisDelivery": [_out("QTCK-ADT-26110009", 1, "M-MPO", 5.0, note=req["no"],
                                                modified="2026-11-02T08:00:00", bill_type="客供领料其他出库单")]},
                     seen)
    from app import db as dbmod

    with dbmod.SessionLocal() as db:
        stats = doc_sync.sync_docs(db, reader=reader)
        db.commit()
    assert (stats["created"], stats["auto_bound"]) == (1, 1)
    line = org.ok(org.get("a1", "/api/lines"))[0]
    assert line["erp_doc_no"] == "QTCK-ADT-26110009" and line["status"] == "S0" and line["qty"] == "5"
    org.ok(org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("a1")]}))
    org.ok(org.post("keeper", "/api/recon/run"))
    assert not [d for d in org.ok(org.get("fin", "/api/recon/diffs")) if d["diff"] != "0"]


def test_k3_reader_fetch_materials_by_codes_with_cross_org_fallback_and_doc_backfill(org):
    """K3CloudReader 按编码补查物料：优先查当前组织，未命中的不限组织补查，并能在空物料库下一次性拉通领料单与按单取单。"""
    from app import db as dbmod
    from app.db.models import Material

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "LoginByAppSecret" in request.url.path:
            return httpx.Response(200, json={"LoginResultType": 1, "KDSVCSessionId": "sid-1"})
        q = json.loads(body["parameters"][0])
        seen.append(q)
        if q["FormId"] == "STK_MisDelivery":
            return httpx.Response(200, json=[
                _out("QTCK-BK-001", 1, "MAT-ORG100", 5.0, note="", modified="2026-11-02T09:00:00"),
                _out("QTCK-BK-001", 2, "MAT-SHARED", 2.0, note="", modified="2026-11-02T09:00:00"),
            ])
        if q["FormId"] == "STK_MISCELLANEOUS":
            return httpx.Response(200, json=[_in("QTRK-BK-001", 1, "MAT-RET-DIS", 3.0)])
        if q["FormId"] == "BD_MATERIAL":
            f = q["FilterString"]
            if "FUseOrgId.FNumber='100'" in f:
                rows = []
                if "'MAT-ORG100'" in f:
                    rows.append([1001, "MAT-ORG100", "本组织物料", "S1", "米", "光缆", "C", "A", "2026-11-01T10:00:00"])
                if "'MAT-RET-DIS'" in f:
                    rows.append([1003, "MAT-RET-DIS", "退料禁用料", "S3", "个", "散件", "C", "B", "2026-11-01T10:00:00"])
                return httpx.Response(200, json=rows)
            if "'MAT-SHARED'" in f:
                return httpx.Response(200, json=[
                    [1002, "MAT-SHARED", "跨组织物料", "S2", "套", "共享", "C", "A", "2026-11-01T10:00:00"]
                ])
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[])

    with dbmod.SessionLocal() as db:
        db.query(Material).delete()
        db.commit()

    seen = []
    client = k3cloud.K3Client("http://k3.test/k3cloud/", "acct", "user", "app", "secret",
                              transport=httpx.MockTransport(handler))
    reader = k3cloud.K3CloudReader(client, use_org="100")

    with dbmod.SessionLocal() as db:
        stats = doc_sync.sync_docs(db, reader=reader)
        ret_doc = doc_sync.fetch_one(db, "QTRK-BK-001", "TL", reader=reader)
        db.commit()

    assert (stats["created"], stats["error_count"], stats["materials_created"]) == (1, 0, 2)
    assert ret_doc.no == "QTRK-BK-001" and len(ret_doc.lines) == 1
    mat_queries = [q["FilterString"] for q in seen if q["FormId"] == "BD_MATERIAL"]
    assert any("FUseOrgId.FNumber='100'" in f and "'MAT-ORG100'" in f and "'MAT-SHARED'" in f for f in mat_queries)
    assert any("FUseOrgId" not in f and "'MAT-SHARED'" in f for f in mat_queries)  # 跨组织回查兜底
    with dbmod.SessionLocal() as db:
        from sqlalchemy import select

        mats = {m.code: m for m in db.scalars(select(Material))}
        assert mats["MAT-ORG100"].active is True
        assert mats["MAT-SHARED"].active is True
        assert mats["MAT-RET-DIS"].active is False


def test_bind_any_status_recon_only_approved_and_recon_confirms_posted(org, ref):
    """端到端校验新口径：
    1. 拉取不限状态，同步单据默认 posted=False，并落库展示 FDocumentStatus/FCancelStatus/FBillTypeID.FName/FModifyDate；
    2. 任何状态（含创建 A、已作废 B）均可绑定/自动绑定，但未审核或已作废不可签收、不参与对账、不可确认过账；
    3. 金蝶审核（C 未作废）后即可签收与参与对账；「是否过账」仅由对账专员（RECON）或管理员手动确认，后续同步不覆盖。
    """
    from app import db as dbmod
    from app.core.security import hash_password
    from app.db.models import User
    from .conftest import PW

    with dbmod.SessionLocal() as db:
        db.add_all([
            User(username="k_pure", name="纯领料员", roles="USER,KEEPER", password_hash=hash_password(PW)),
            User(username="r_pure", name="纯对账员", roles="USER,RECON", password_hash=hash_password(PW)),
        ])
        db.commit()

    req1 = make_req(org, ref, qty=10)
    org.ok(org.post("lead_a", f"/api/requisitions/{req1['id']}/decide", {"approve": True}))
    req2 = make_req(org, ref, qty=5, material="M-MPO")
    org.ok(org.post("lead_a", f"/api/requisitions/{req2['id']}/decide", {"approve": True}))

    # 1. 拉取「创建 A」和「已审核但已作废 C+B」两张单据：均自动绑定、默认未过账、带完整金蝶字段
    seen = []
    reader1 = _reader({"STK_MisDelivery": [
        _out("QTCK-NEW-A", 1, "M-CABLE", 10.0, status="A", cancel="A", note=req1["no"],
             modified="2026-11-02T08:00:00", bill_type="研发测试其他出库单"),
        _out("QTCK-NEW-CAN", 1, "M-MPO", 5.0, status="C", cancel="B", note=req2["no"],
             modified="2026-11-02T08:05:00", bill_type="客供领料其他出库单"),
    ]}, seen)
    with dbmod.SessionLocal() as db:
        st = doc_sync.sync_docs(db, reader=reader1)
        db.commit()
    assert (st["created"], st["auto_bound"]) == (2, 2)

    docs = {d["no"]: d for d in org.ok(org.get("r_pure", "/api/erp/docs"))}
    d_a, d_can = docs["QTCK-NEW-A"], docs["QTCK-NEW-CAN"]
    assert (d_a["posted"], d_a["erp_doc_status"], d_a["erp_doc_status_name"],
            d_a["erp_cancel_status"], d_a["erp_cancel_status_name"], d_a["erp_bill_type"], d_a["erp_approved"]) == (
        False, "A", "创建", "A", "未作废", "研发测试其他出库单", False
    )
    assert d_a["erp_modified_at"] == "2026-11-02 08:00:00"
    assert (d_can["posted"], d_can["erp_doc_status"], d_can["erp_cancel_status"], d_can["erp_approved"]) == (
        False, "C", "B", False
    )

    # 未审核/已作废：不可签收、不进对账统计与差异、纯对账员不可确认过账、纯领料员无过账权限
    lines = {l["erp_doc_no"]: l for l in org.ok(org.get("a1", "/api/lines"))}
    assert org.post("a1", f"/api/lines/{lines['QTCK-NEW-A']['id']}/sign", {"photos": [org.photo("a1")]}).status_code == 400
    assert org.post("a1", f"/api/lines/{lines['QTCK-NEW-CAN']['id']}/sign", {"photos": [org.photo("a1")]}).status_code == 400
    org.ok(org.post("r_pure", "/api/recon/run"))
    assert org.ok(org.get("r_pure", "/api/recon/summary"))["docs"] == 0
    assert org.ok(org.get("r_pure", "/api/recon/diffs")) == []
    assert org.post("k_pure", f"/api/erp/docs/{d_a['id']}/posted?posted=true").status_code == 403
    assert org.post("r_pure", f"/api/erp/docs/{d_a['id']}/posted?posted=true").status_code == 400
    assert org.post("r_pure", f"/api/erp/docs/{d_can['id']}/posted?posted=true").status_code == 400

    # 2. 金蝶将 QTCK-NEW-A 审核为 C（未作废）：同步后 posted 仍为 False，但可签收、进入对账
    reader2 = _reader({"STK_MisDelivery": [
        _out("QTCK-NEW-A", 1, "M-CABLE", 10.0, status="C", cancel="A", note=req1["no"],
             modified="2026-11-02T09:00:00", bill_type="研发测试其他出库单"),
    ]}, seen)
    with dbmod.SessionLocal() as db:
        st2 = doc_sync.sync_docs(db, reader=reader2)
        db.commit()
    assert st2["updated"] == 1
    d_a2 = next(d for d in org.ok(org.get("r_pure", "/api/erp/docs?erp_doc_status=C&posted=0")) if d["no"] == "QTCK-NEW-A")
    assert d_a2["posted"] is False and d_a2["erp_approved"] is True
    assert any(t["kind"] == "SIGN" for t in org.ok(org.get("a1", "/api/todos")))
    # 无需等待对账员点过账即可签收，且已参与对账
    org.ok(org.post("a1", f"/api/lines/{lines['QTCK-NEW-A']['id']}/sign", {"photos": [org.photo("a1")]}))
    org.ok(org.post("r_pure", "/api/recon/run"))
    assert org.ok(org.get("r_pure", "/api/recon/summary"))["docs"] == 1

    # 3. 纯领料员仍无权点过账；纯对账员核对无误后手动确认过账；后续再次同步不覆盖 posted=True
    assert org.post("k_pure", f"/api/erp/docs/{d_a['id']}/posted?posted=true").status_code == 403
    posted_doc = org.ok(org.post("r_pure", f"/api/erp/docs/{d_a['id']}/posted?posted=true"))
    assert posted_doc["posted"] is True
    assert [d["no"] for d in org.ok(org.get("r_pure", "/api/erp/docs?erp_doc_status=C&posted=1"))] == ["QTCK-NEW-A"]

    reader3 = _reader({"STK_MisDelivery": [
        _out("QTCK-NEW-A", 1, "M-CABLE", 10.0, status="C", cancel="A", note=f"{req1['no']} 备注补充",
             modified="2026-11-02T10:00:00", bill_type="研发测试其他出库单"),
    ]}, seen)
    with dbmod.SessionLocal() as db:
        doc_sync.sync_docs(db, reader=reader3)
        db.commit()
    d_after = next(d for d in org.ok(org.get("r_pure", "/api/erp/docs")) if d["no"] == "QTCK-NEW-A")
    assert d_after["posted"] is True and "备注补充" in d_after["remark"]

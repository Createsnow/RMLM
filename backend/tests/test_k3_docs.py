"""金蝶单据接入：研发领料（其他出库单中"研发测试其他出库单""客供领料其他出库单"类型）批量增量拉取；退料 / 报废单按单号取回。

金蝶不真正连接：用 httpx.MockTransport 模拟 WebAPI，返回列与《其他出库单》《其他入库单》文档里的全查格式一致。
"""
import asyncio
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
    """by_form: {表单: [行…]}，按 FilterString 与 StartRow / Limit 分页返回。"""
    import re as _re

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "LoginByAppSecret" in request.url.path:
            return httpx.Response(200, json={"LoginResultType": 1, "KDSVCSessionId": "sid-1"})
        q = json.loads(body["parameters"][0])
        seen.append(q)
        form = q["FormId"]
        fields = [f.strip() for f in q["FieldKeys"].split(",") if f.strip()]
        all_fields = k3cloud.DOC_FIELDS.get(form, ())
        rows = list(by_form.get(form, []))
        flt = q.get("FilterString") or ""
        if "FBillNo='" in flt:
            no = flt.split("FBillNo='")[1].split("'")[0]
            rows = [r for r in rows if r[0] == no]
        m_in = _re.search(r"FBillNo IN \(([^)]+)\)", flt)
        if m_in:
            nos = {x.strip().strip("'") for x in m_in.group(1).split(",")}
            rows = [r for r in rows if r[0] in nos]
        m_src = _re.search(r"FSrcBillTypeId='([^']+)'", flt)
        if m_src and "FSrcBillTypeId" in all_fields:
            idx = all_fields.index("FSrcBillTypeId")
            rows = [r for r in rows if len(r) > idx and r[idx] == m_src.group(1)]
        m_bt = _re.search(r"FBillTypeID\.FName IN \(([^)]+)\)", flt)
        if m_bt and "FBillTypeID.FName" in all_fields:
            bts = {x.strip().strip("'") for x in m_bt.group(1).split(",")}
            bt_idx = all_fields.index("FBillTypeID.FName")
            bt_no_idx = all_fields.index("FBillTypeID.FNumber") if "FBillTypeID.FNumber" in all_fields else None
            rows = [
                r for r in rows
                if (len(r) > bt_idx and r[bt_idx] in bts)
                or (bt_no_idx is not None and len(r) > bt_no_idx and r[bt_no_idx] in bts)
            ]
        # 若调用方只查部分列（如反查 FBillNo），按请求字段投影
        if all_fields and fields != list(all_fields):
            idx_map = {k: i for i, k in enumerate(all_fields)}
            rows = [[(r[idx_map[k]] if k in idx_map and idx_map[k] < len(r) else None) for k in fields] for r in rows]
        return httpx.Response(200, json=rows[q["StartRow"]:q["StartRow"] + q["Limit"]])
    return httpx.MockTransport(handler)


def _out(no, seq, mat, base_qty, status="C", cancel="A", note="REQ-20261102-0001", price=0.0, proj=" ", head_proj=" ",
         modified="2026-11-20T10:00:00.123", bill_type="研发测试其他出库单", entry_id=None,
         src_bill_type="", src_bill_no="", src_entry_id=None):
    # 列顺序 = DOC_FIELDS[STK_MisDelivery]
    return [no, "2026-11-13T00:00:00", status, cancel, note, head_proj, modified, bill_type,
            (entry_id if entry_id is not None else 1000 + seq), seq, mat, base_qty, price, proj,
            src_bill_type, src_bill_no, src_entry_id]


def _in(no, seq, mat, base_qty, status="C", cancel="A", note="研发退料",
        modified="2026-11-20T11:00:00", bill_type="标准其他入库单", bill_type_no="",
        entry_id=None, src_bill_type="", src_bill_no="", src_entry_id=None):
    # 列顺序 = DOC_FIELDS[STK_MISCELLANEOUS]
    return [no, "2026-11-20T00:00:00", status, cancel, note, modified, bill_type,
            (entry_id if entry_id is not None else 2000 + seq), seq, mat, base_qty, 0.0, " ",
            bill_type_no, src_bill_type, src_bill_no, src_entry_id]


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

    async def _fetch():
        try:
            return await reader.fetch_docs(datetime(2026, 11, 1))
        finally:
            await reader.close()

    docs = asyncio.run(_fetch())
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
    # 金蝶拉取结果只含金蝶原始字段，不含本系统对账过账字段 posted
    assert "posted" not in d1
    assert (d1["doc_type"], d1["doc_date"], d1["remark"]) == ("LL", date(2026, 11, 13), "REQ-20261102-0001")
    assert d1["erp_doc_status"] == "C" and d1["erp_cancel_status"] == "A"
    assert d1["erp_bill_type"] == "研发测试其他出库单"
    assert d1["erp_modified_at"] == datetime(2026, 11, 20, 10, 0, 0, 123000)
    assert d1["modified_at"] == datetime(2026, 11, 20, 10, 0, 0, 123000)
    assert d1["lines"] == [
        {"line_no": 1, "material_code": "M-CABLE", "qty": 80.0, "unit_price": 2.5, "project_code": "PDJ001",
         "ref_line_no": None, "erp_entry_id": 1001, "src_bill_type": None, "src_bill_no": None, "src_entry_id": None},
        {"line_no": 2, "material_code": "M-MPO", "qty": 5.0, "unit_price": None, "project_code": "PDJ002",
         "ref_line_no": None, "erp_entry_id": 1002, "src_bill_type": None, "src_bill_no": None, "src_entry_id": None}]
    assert all("posted" not in d for d in docs)
    assert docs[1]["erp_doc_status"] == "A"
    assert docs[2]["erp_doc_status"] == "D"
    assert docs[3]["erp_doc_status"] == "C" and docs[3]["erp_cancel_status"] == "B"


def test_fetch_doc_by_number_picks_form_by_prefix():
    seen = []
    reader = _reader({"STK_MISCELLANEOUS": [_in("QTRK2611000001", 1, "M-CABLE", 4.0)],
                      "STK_MisDelivery": [_out("XX-1", 1, "M-CABLE", -2.0)]}, seen)

    async def _run():
        try:
            d = await reader.fetch_doc("QTRK2611000001", "TL")
            assert seen[0]["FormId"] == "STK_MISCELLANEOUS" and "FBillNo='QTRK2611000001'" in seen[0]["FilterString"]
            assert "FDocumentStatus" not in seen[0]["FilterString"]
            assert "FBillTypeID" not in seen[0]["FilterString"]  # 退料 / 报废单不限单据类型
            assert "posted" not in d
            assert (d["doc_type"], d["erp_doc_status"], d["erp_cancel_status"], d["lines"][0]["qty"]) == (
                "TL", "C", "A", 4.0
            )
            assert d["erp_bill_type"] == "标准其他入库单"
            # 单号认不出前缀：两张表单都查；退货方向的负数量取绝对值
            seen.clear()
            d = await reader.fetch_doc("XX-1", "BF")
            assert [q["FormId"] for q in seen] == ["STK_MISCELLANEOUS", "STK_MisDelivery"]
            assert d["lines"][0]["qty"] == 2.0
            assert await reader.fetch_doc("QTRK-NOPE", "TL") is None
        finally:
            await reader.close()

    asyncio.run(_run())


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
    return {"no": no, "doc_date": clock.today(),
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

    async def _sync_ll():
        try:
            async with dbmod.SessionLocal() as db:
                res = await doc_sync.sync_docs(db, reader=reader)
                await db.commit()
                return res
        finally:
            await reader.close()

    stats = asyncio.run(_sync_ll())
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

    async def _sync_ll():
        try:
            async with dbmod.SessionLocal() as db:
                res = await doc_sync.sync_docs(db, reader=reader)
                await db.commit()
                return res
        finally:
            await reader.close()

    stats = asyncio.run(_sync_ll())
    assert (stats["created"], stats["auto_bound"]) == (1, 1)
    line = org.ok(org.get("a1", "/api/lines"))[0]
    assert line["erp_doc_no"] == "QTCK-ADT-26110009" and line["status"] == "S0" and line["qty"] == "5"
    org.ok(org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("a1")]}))
    org.ok(org.post("keeper", "/api/recon/run"))
    assert not [d for d in org.ok(org.get("fin", "/api/recon/diffs")) if d["diff"] != "0"]


def test_k3_reader_fetch_materials_by_codes_with_cross_org_fallback_and_doc_backfill(org):
    """K3CloudReader 按编码补查物料：优先查当前组织，未命中的不限组织补查，并能在空物料库下一次性拉通领料单与按单取单。"""
    from app import db as dbmod
    from sqlalchemy import delete, select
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
            return httpx.Response(200, json=[
                _in("QTRK-BK-001", 1, "MAT-RET-DIS", 3.0,
                    src_bill_type="STK_MisDelivery", src_bill_no="QTCK-BK-001", src_entry_id=1001)
            ])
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

    seen = []

    async def _run_backfill():
        async with dbmod.SessionLocal() as db:
            await db.execute(delete(Material))
            await db.commit()

        client = k3cloud.K3Client("http://k3.test/k3cloud/", "acct", "user", "app", "secret",
                                  transport=httpx.MockTransport(handler))
        reader = k3cloud.K3CloudReader(client, use_org="100")
        try:
            async with dbmod.SessionLocal() as db:
                st = await doc_sync.sync_docs(db, reader=reader)
                rd = await doc_sync.fetch_one(db, "QTRK-BK-001", "TL", reader=reader)
                await db.commit()
                rd_no, rd_len = rd.no, len(rd.lines)
        finally:
            await reader.close()

        async with dbmod.SessionLocal() as db:
            mats = {m.code: m for m in (await db.scalars(select(Material))).all()}
        return st, rd_no, rd_len, mats

    stats, ret_doc_no, ret_doc_len, mats = asyncio.run(_run_backfill())

    assert (stats["created"], stats["error_count"], stats["materials_created"]) == (2, 0, 3)
    assert (stats["out_created"], stats["in_created"]) == (1, 1)
    assert ret_doc_no == "QTRK-BK-001" and ret_doc_len == 1
    mat_queries = [q["FilterString"] for q in seen if q["FormId"] == "BD_MATERIAL"]
    assert any(
        "FUseOrgId.FNumber='100'" in f and "'MAT-ORG100'" in f and "'MAT-SHARED'" in f and "'MAT-RET-DIS'" in f
        for f in mat_queries
    )
    assert any("FUseOrgId" not in f and "'MAT-SHARED'" in f for f in mat_queries)  # 跨组织回查兜底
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

    async def _seed_pure_users():
        async with dbmod.SessionLocal() as db:
            db.add_all([
                User(username="k_pure", name="纯领料员", roles="USER,KEEPER", password_hash=hash_password(PW)),
                User(username="r_pure", name="纯对账员", roles="USER,RECON", password_hash=hash_password(PW)),
            ])
            await db.commit()

    asyncio.run(_seed_pure_users())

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
    async def _sync_r(r):
        try:
            async with dbmod.SessionLocal() as db:
                res = await doc_sync.sync_docs(db, reader=r)
                await db.commit()
                return res
        finally:
            await r.close()

    st = asyncio.run(_sync_r(reader1))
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
    st2 = asyncio.run(_sync_r(reader2))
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
    asyncio.run(_sync_r(reader3))
    d_after = next(d for d in org.ok(org.get("r_pure", "/api/erp/docs")) if d["no"] == "QTCK-NEW-A")
    assert d_after["posted"] is True and d_after["posted_by"] == "纯对账员" and d_after["posted_at"]
    assert "备注补充" in d_after["remark"]


def test_recon_posting_tabs_batch_post_and_month_close_gate(org, ref):
    """验证单据过账专页查询、批量原子过账、留痕（posted_by/posted_at）、纯领料员禁直设过账、导入默认未过账及月末关账强校验。"""
    import io
    from openpyxl import Workbook

    from app import db as dbmod
    from app.core.security import hash_password
    from app.db.models import User
    from .conftest import PW

    async def _seed_pure_users():
        async with dbmod.SessionLocal() as db:
            db.add_all([
                User(username="k_pure", name="纯领料员", roles="USER,KEEPER", password_hash=hash_password(PW)),
                User(username="r_pure", name="纯对账员", roles="USER,RECON", password_hash=hash_password(PW)),
            ])
            await db.commit()

    asyncio.run(_seed_pure_users())

    # 1. 准备 10 月与 11 月两笔已审核领料单（均由同步拉入，初始未过账），以及一张 11 月未审核单据（不阻断关账）
    clock.set_now(datetime(2026, 10, 15, 9, 0))
    req_oct = make_req(org, ref, qty=5)
    org.ok(org.post("lead_a", f"/api/requisitions/{req_oct['id']}/decide", {"approve": True}))
    clock.set_now(datetime(2026, 11, 5, 9, 0))
    req_nov = make_req(org, ref, qty=8)
    org.ok(org.post("lead_a", f"/api/requisitions/{req_nov['id']}/decide", {"approve": True}))

    seen = []
    rows = [
        ["QTCK-OCT-01", "2026-10-15T00:00:00", "C", "A", req_oct["no"], " ", "2026-10-15T10:00:00", "研发测试其他出库单",
         1001, 1, "M-CABLE", 5.0, 2.5, "PDJ001"],
        ["QTCK-NOV-01", "2026-11-05T00:00:00", "C", "A", req_nov["no"], " ", "2026-11-05T10:00:00", "研发测试其他出库单",
         1002, 1, "M-CABLE", 8.0, 2.5, "PDJ001"],
        ["QTCK-NOV-DRAFT", "2026-11-06T00:00:00", "A", "A", "", " ", "2026-11-06T10:00:00", "研发测试其他出库单",
         1003, 1, "M-CABLE", 2.0, 2.5, "PDJ001"],
    ]
    reader = _reader({"STK_MisDelivery": rows}, seen)
    async def _sync_r4():
        try:
            async with dbmod.SessionLocal() as db:
                res = await doc_sync.sync_docs(db, reader=reader)
                await db.commit()
                return res
        finally:
            await reader.close()

    st = asyncio.run(_sync_r4())
    assert (st["created"], st["auto_bound"]) == (3, 2)

    # 签收两笔已审核领料单，使账目完全平账
    for ln in org.ok(org.get("a1", "/api/lines")):
        org.ok(org.post("a1", f"/api/lines/{ln['id']}/sign", {"photos": [org.photo("a1")]}))
    org.ok(org.post("r_pure", "/api/recon/run"))

    # 无论谁手工录入（哪怕管理员）且传入任意扩展字段，新建单据一律未过账；Excel 导入同样保持 posted=False
    man_doc = org.ok(org.post("admin", "/api/erp/docs", {
        "no": "AB-NOV-01", "doc_type": "AB", "doc_date": "2026-11-07", "posted": True,
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-CABLE", "qty": 3}],
    }))
    assert man_doc["posted"] is False and man_doc["posted_by"] is None and man_doc["erp_approved"] is True
    # API 同步单据禁止手工改金蝶状态；手工单据可由领料专员改金蝶状态（纯对账员无权）
    api_doc_id = next(d["id"] for d in org.ok(org.get("k_pure", "/api/erp/docs")) if d["no"] == "QTCK-NOV-01")
    assert org.post("k_pure", f"/api/erp/docs/{api_doc_id}/erp-status", {"erp_doc_status": "D"}).status_code == 400
    assert org.post("r_pure", f"/api/erp/docs/{man_doc['id']}/erp-status", {"erp_doc_status": "A"}).status_code == 403
    # 开一张调整单平掉 AB-NOV-01 的无绑定差额，且 TZ 本身不卡过账
    tz = org.ok(org.post("k_pure", "/api/erp/docs", {
        "no": "TZ-NOV-01", "doc_type": "TZ", "doc_date": "2026-11-08",
        "erp_doc_status": "C", "erp_cancel_status": "A", "ref_doc_no": "AB-NOV-01",
        "lines": [{"material_code": "M-CABLE", "qty": -3, "ref_line_no": 1}],
    }))
    org.ok(org.post("fin", f"/api/erp/docs/{tz['id']}/finance-approve"))

    # 验证 Excel 导入把第 4 列映射为金蝶审核态且默认未过账
    wb = Workbook()
    ws = wb.active
    ws.append(["单据号", "类型", "日期", "金蝶已审核", "备注", "原单号", "行号", "物料编码", "数量", "单价", "项目号", "原单行号"])
    ws.append(["AB-IMP-DRAFT", "AB", "2026-11-09", "否", "", "", 1, "M-CABLE", 1, "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    imp_res = org.c.post(
        "/api/erp/docs/import",
        headers=org._h("k_pure"),
        files={"file": ("docs.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert imp_res.status_code == 200 and imp_res.json()["count"] == 1
    imp_doc = next(d for d in org.ok(org.get("k_pure", "/api/erp/docs")) if d["no"] == "AB-IMP-DRAFT")
    assert imp_doc["erp_doc_status"] == "A" and imp_doc["erp_approved"] is False and imp_doc["posted"] is False

    # 2. 对账页查询：待过账只出 erp_approved=1 & posted=0 & exclude_tz=true；管理员（MANAGER）只读可见
    pending_all = org.ok(org.get("vp", "/api/erp/docs?erp_approved=1&posted=0&exclude_tz=true"))
    assert {d["no"] for d in pending_all} == {"QTCK-OCT-01", "QTCK-NOV-01", "AB-NOV-01"}
    pending_nov = org.ok(org.get("r_pure", "/api/erp/docs?erp_approved=1&posted=0&exclude_tz=true&period=2026-11"))
    assert {d["no"] for d in pending_nov} == {"QTCK-NOV-01", "AB-NOV-01"}
    assert org.ok(org.get("r_pure", "/api/erp/docs?posted=1&exclude_tz=true")) == []

    # 汇总与各月统计准确体现待过账与已过账数
    org.ok(org.post("r_pure", "/api/recon/run"))
    sm = org.ok(org.get("r_pure", "/api/recon/summary"))
    assert (sm["docs"], sm["posted_docs"], sm["unposted_docs"]) == (3, 0, 3)
    periods_map = {p["period"]: p for p in org.ok(org.get("fin", "/api/recon/periods"))}
    assert (periods_map["2026-10"]["unposted_docs"], periods_map["2026-10"]["posted_docs"]) == (1, 0)
    assert (periods_map["2026-11"]["unposted_docs"], periods_map["2026-11"]["posted_docs"]) == (2, 0)

    # 3. 批量过账原子性校验：包含未审核单据时整批回滚；纯领料员 403
    by_no = {d["no"]: d for d in org.ok(org.get("r_pure", "/api/erp/docs"))}
    assert org.post("k_pure", "/api/erp/docs/posted-batch", {"doc_ids": [by_no["QTCK-OCT-01"]["id"]], "posted": True}).status_code == 403
    bad_batch = org.post("r_pure", "/api/erp/docs/posted-batch", {
        "doc_ids": [by_no["QTCK-OCT-01"]["id"], by_no["QTCK-NOV-DRAFT"]["id"]],
        "posted": True,
    })
    assert bad_batch.status_code == 400 and "尚未审核" in bad_batch.json()["detail"]
    # 整批回滚后 QTCK-OCT-01 仍为未过账
    assert {d["no"] for d in org.ok(org.get("r_pure", "/api/erp/docs?erp_approved=1&posted=0&exclude_tz=true"))} == {
        "QTCK-OCT-01", "QTCK-NOV-01", "AB-NOV-01"
    }

    # 4. 月末关账强校验：11 月已平账但仍有未过账单据（含更早 10 月未过账单），必须拦住
    clock.set_now(datetime(2026, 12, 2, 10, 0))
    # 先只确认 11 月两张，留 10 月未确认：关 11 月仍被 10 月未过账单拦住
    res_nov = org.ok(org.post("r_pure", "/api/erp/docs/posted-batch", {
        "doc_ids": [by_no["QTCK-NOV-01"]["id"], by_no["AB-NOV-01"]["id"]],
        "posted": True,
    }))
    assert res_nov["count"] == 2
    assert all(d["posted"] is True and d["posted_by"] == "纯对账员" and d["posted_at"] for d in res_nov["docs"])
    assert {d["no"] for d in org.ok(org.get("r_pure", "/api/erp/docs?posted=1&exclude_tz=true"))} == {
        "QTCK-NOV-01", "AB-NOV-01"
    }
    r_block = org.post("fin", "/api/recon/close/2026-11")
    assert r_block.status_code == 400 and "未确认过账" in r_block.json()["detail"] and "QTCK-OCT-01" in r_block.json()["detail"]

    # 未关账前支持撤回过账并清除 posted_by / posted_at
    rev_doc = org.ok(org.post("r_pure", f"/api/erp/docs/{by_no['AB-NOV-01']['id']}/posted?posted=false"))
    assert rev_doc["posted"] is False and rev_doc["posted_by"] is None and rev_doc["posted_at"] is None

    # 全部确认过账后（未审核单据 QTCK-NOV-DRAFT、AB-IMP-DRAFT 与已复核 TZ 不阻断），11 月顺利关账
    org.ok(org.post("r_pure", "/api/erp/docs/posted-batch", {
        "doc_ids": [by_no["QTCK-OCT-01"]["id"], by_no["AB-NOV-01"]["id"]],
        "posted": True,
    }))
    sm2 = org.ok(org.get("r_pure", "/api/recon/summary"))
    assert (sm2["docs"], sm2["posted_docs"], sm2["unposted_docs"]) == (3, 3, 0)
    org.ok(org.post("fin", "/api/recon/close/2026-11"))
    # 关账后已过账单据标记 period_closed=True，不可再撤回过账，也不能修改手工单据的金蝶状态
    posted_after = {d["no"]: d for d in org.ok(org.get("r_pure", "/api/erp/docs?posted=1&exclude_tz=true"))}
    assert posted_after["QTCK-NOV-01"]["period_closed"] is True
    assert org.post("r_pure", f"/api/erp/docs/{by_no['QTCK-NOV-01']['id']}/posted?posted=false").status_code == 400
    assert org.post("k_pure", f"/api/erp/docs/{man_doc['id']}/erp-status", {"erp_doc_status": "D"}).status_code == 400


def test_erp_docs_three_tabs_summary_and_migrated_business_filters(org, ref):
    """验证 ERP 单据三页签（开单/退单/调整单）分组筛选、汇总计数，以及迁移至退库/报废与对账页的过滤与经办人字段。"""
    d_ll = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "LL-TAB-01", "doc_type": "LL", "doc_date": "2026-11-10",
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-CABLE", "qty": 5}],
    }))
    d_ab = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "AB-TAB-01", "doc_type": "AB", "doc_date": "2026-11-10",
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-CABLE", "qty": 2}],
    }))
    d_tl = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "TL-TAB-01", "doc_type": "TL", "doc_date": "2026-11-11",
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-CABLE", "qty": 1}],
    }))
    d_bf = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "BF-TAB-01", "doc_type": "BF", "doc_date": "2026-11-11",
        "erp_doc_status": "A", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-CABLE", "qty": 1}],
    }))
    d_tz = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "TZ-TAB-01", "doc_type": "TZ", "doc_date": "2026-11-12",
        "erp_doc_status": "C", "erp_cancel_status": "A", "ref_doc_no": "LL-TAB-01",
        "lines": [{"material_code": "M-CABLE", "qty": -1, "ref_line_no": 1}],
    }))

    # 1. 三页签分组过滤
    issue_docs = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB"))
    assert {d["no"] for d in issue_docs} == {d_ll["no"], d_ab["no"]}
    return_docs = org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF"))
    assert {d["no"] for d in return_docs} == {d_tl["no"], d_bf["no"]}
    tz_docs = org.ok(org.get("keeper", "/api/erp/docs?doc_types=TZ"))
    assert {d["no"] for d in tz_docs} == {d_tz["no"]}

    # 2. 汇总计数与对账页待复核调整单计数
    sm = org.ok(org.get("keeper", "/api/erp/docs/summary"))
    assert (sm["issue"], sm["return"], sm["adjust"], sm["total"]) == (2, 2, 1, 5)
    assert (sm["pending_receive"], sm["received_docs"], sm["pending_tz"]) == (1, 0, 1)
    recon_sm = org.ok(org.get("fin", "/api/recon/summary"))
    assert recon_sm["pending_tz"] == 1

    # 3. 退库与报废页：按 received=0/1 过滤，确认实物收货后返回 received_by 且计数更新
    assert {d["no"] for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&received=0"))} == {"TL-TAB-01", "BF-TAB-01"}
    assert org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&received=1")) == []
    org.ok(org.post("keeper", f"/api/erp/docs/{d_tl['id']}/receive"))
    rec_list = org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&received=1"))
    assert len(rec_list) == 1 and rec_list[0]["no"] == "TL-TAB-01" and rec_list[0]["received_by"] == "领料员"

    # 4. 对账与关账页：按 finance_approved=0/1 过滤，调整单复核后返回 finance_by 且待复核计数归零
    assert [d["no"] for d in org.ok(org.get("fin", "/api/erp/docs?doc_types=TZ&finance_approved=0"))] == ["TZ-TAB-01"]
    org.ok(org.post("fin", f"/api/erp/docs/{d_tz['id']}/finance-approve"))
    app_tz = org.ok(org.get("fin", "/api/erp/docs?doc_types=TZ&finance_approved=1"))
    assert len(app_tz) == 1 and app_tz[0]["finance_by"] == "关账复核员" and app_tz[0]["finance_approved"] is True
    sm2 = org.ok(org.get("keeper", "/api/erp/docs/summary"))
    assert (sm2["pending_receive"], sm2["received_docs"], sm2["pending_tz"]) == (0, 1, 0)
    assert org.ok(org.get("fin", "/api/recon/summary"))["pending_tz"] == 0


def test_fetch_in_docs_syncs_all_types_by_default_and_maps_scrap_to_bf(monkeypatch):
    """其他入库单默认按源单关联研发领料过滤（K3_IN_ONLY_LINKED_LL=1），屏蔽生产补料报废与非研发入库；
    命中 K3_BF_BILL_TYPES（默认「报废品其他入库单」）归类为 BF，其余归类为 TL；关闭开关时可拉全部类型。"""
    assert settings.k3_bf_bill_types == ["报废品其他入库单"]
    assert settings.k3_tl_bill_types == []
    assert settings.k3_in_only_linked_ll is True

    seen = []
    out_rows = [
        _out("QTCK-RD-01", 1, "M-CABLE", 10.0, bill_type="研发测试其他出库单", entry_id=5001),
        _out("QTCK-RD-02", 1, "M-MPO", 10.0, bill_type="客供领料其他出库单", entry_id=5002),
        _out("QTCK-STD-99", 1, "M-CABLE", 10.0, bill_type="标准其他出库单", entry_id=5099),
    ]
    rows = [
        _in("QTRK-2612-0001", 1, "M-CABLE", 4.0, bill_type="标准其他入库单", modified="2026-11-20T10:00:00",
            src_bill_type="STK_MisDelivery", src_bill_no="QTCK-RD-01", src_entry_id=5001),
        _in("QTRK-2612-0002", 1, "M-MPO", 2.0, bill_type="报废品其他入库单", modified="2026-11-20T10:15:00",
            src_bill_type="STK_MisDelivery", src_bill_no="QTCK-RD-02", src_entry_id=5002),
        _in("QTRK-2612-0003", 1, "M-CABLE", 1.5, status="A", bill_type="试样物料其他入库单",
            modified="2026-11-20T10:20:00", src_bill_type="STK_MisDelivery", src_bill_no="QTCK-RD-01", src_entry_id=5001),
        _in("QTRK-2612-0004", 1, "M-MPO", 3.0, bill_type="客供来料其他入库单", modified="2026-11-20T10:30:00",
            bill_type_no="QTRKD02_SYS", src_bill_type="STK_MisDelivery", src_bill_no="QTCK-RD-02", src_entry_id=5002),
        # 车间生产补料报废 & 非研发标准其他出库单报废：默认应被过滤掉
        _in("QTRK-PRD-DROP", 1, "M-CABLE", 9.0, bill_type="报废品其他入库单", modified="2026-11-20T10:35:00",
            src_bill_type="PRD_FeedMtrl", src_bill_no="SCBL-001", src_entry_id=9001),
        _in("QTRK-NONRD-DROP", 1, "M-CABLE", 7.0, bill_type="报废品其他入库单", modified="2026-11-20T10:40:00",
            src_bill_type="STK_MisDelivery", src_bill_no="QTCK-STD-99", src_entry_id=5099),
    ]
    reader = _reader({"STK_MISCELLANEOUS": rows, "STK_MisDelivery": out_rows}, seen)

    async def _fetch():
        try:
            # 已知 QTCK-RD-01 在本地，QTCK-RD-02 与 QTCK-STD-99 须反查金蝶确认是否研发单据
            return await reader.fetch_in_docs(datetime(2026, 11, 1), known_ll_nos={"QTCK-RD-01"})
        finally:
            await reader.close()

    docs = asyncio.run(_fetch())
    f = seen[0]["FilterString"]
    assert seen[0]["FormId"] == "STK_MISCELLANEOUS"
    assert "FStockOrgId.FNumber='100'" in f and "FModifyDate>='2026-11-01 00:00:00'" in f
    assert "FSrcBillTypeId='STK_MisDelivery'" in f
    assert "FBillTypeID" not in f and "FDocumentStatus" not in f
    by_no = {d["no"]: d for d in docs}
    assert set(by_no) == {"QTRK-2612-0001", "QTRK-2612-0002", "QTRK-2612-0003", "QTRK-2612-0004"}
    assert by_no["QTRK-2612-0001"]["doc_type"] == "TL" and by_no["QTRK-2612-0001"]["erp_bill_type"] == "标准其他入库单"
    assert by_no["QTRK-2612-0002"]["doc_type"] == "BF" and by_no["QTRK-2612-0002"]["erp_bill_type"] == "报废品其他入库单"
    assert by_no["QTRK-2612-0002"]["lines"][0]["src_bill_no"] == "QTCK-RD-02"
    assert by_no["QTRK-2612-0002"]["lines"][0]["src_entry_id"] == 5002
    assert by_no["QTRK-2612-0003"]["doc_type"] == "TL" and by_no["QTRK-2612-0003"]["erp_doc_status"] == "A"
    assert by_no["QTRK-2612-0004"]["doc_type"] == "TL"

    # 若后续在 .env 中显式配置了 K3_TL_BILL_TYPES 并关闭源单过滤，则按 TL + BF 类型组合拉全部
    seen2 = []
    monkeypatch.setattr(settings, "k3_in_only_linked_ll", False)
    monkeypatch.setattr(settings, "k3_tl_bill_types", ["标准其他入库单"])
    monkeypatch.setattr(settings, "k3_bf_bill_types", ["报废品其他入库单", "QTRKD02_SYS"])
    reader2 = _reader({"STK_MISCELLANEOUS": rows}, seen2)

    async def _fetch2():
        try:
            return await reader2.fetch_in_docs(datetime(2026, 11, 1))
        finally:
            await reader2.close()

    docs2 = asyncio.run(_fetch2())
    f2 = seen2[0]["FilterString"]
    assert "FSrcBillTypeId" not in f2
    assert "FBillTypeID.FName IN ('标准其他入库单','报废品其他入库单','QTRKD02_SYS')" in f2
    by_no2 = {d["no"]: d for d in docs2}
    assert by_no2["QTRK-2612-0004"]["doc_type"] == "BF"  # 支持按单据类型编码 FNumber 匹配 BF
    assert "QTRK-PRD-DROP" in by_no2


def test_sync_docs_dual_form_independent_watermarks(org, ref, monkeypatch):
    """已有领料单水位时，首次接入其他入库单仍从起始日期回补，且两张表单各自维护增量水位。"""
    from app import db as dbmod
    from app.platform.common import JobState, put_job

    monkeypatch.setattr(settings, "k3_sync_start_date", "2026-08-01")

    async def _seed_ll_watermark():
        async with dbmod.SessionLocal() as db:
            await put_job(db, JobState(name=doc_sync.JOB, last_key="2026-11-02T09:30:00",
                                       last_run_at=datetime(2026, 11, 2, 9, 30)))
            await db.commit()

    asyncio.run(_seed_ll_watermark())

    seen1 = []
    reader1 = _reader({
        "STK_MisDelivery": [
            _out("QTCK-DUAL-1", 1, "M-CABLE", 6.0, note="", modified="2026-11-02T09:45:00", entry_id=3001),
        ],
        "STK_MISCELLANEOUS": [
            _in("QTRK-DUAL-TL", 1, "M-CABLE", 2.0, bill_type="标准其他入库单", modified="2026-10-15T14:00:00",
                src_bill_type="STK_MisDelivery", src_bill_no="QTCK-DUAL-1", src_entry_id=3001),
            _in("QTRK-DUAL-BF", 1, "M-MPO", 1.0, bill_type="报废品其他入库单", modified="2026-10-20T16:30:00",
                src_bill_type="STK_MisDelivery", src_bill_no="QTCK-DUAL-1", src_entry_id=3001),
        ],
    }, seen1)

    async def _run_sync(r):
        try:
            async with dbmod.SessionLocal() as db:
                out = await doc_sync.sync_docs(db, reader=r)
                await db.commit()
                return out
        finally:
            await r.close()

    st1 = asyncio.run(_run_sync(reader1))
    assert (st1["fetched"], st1["created"], st1["out_created"], st1["in_created"]) == (3, 3, 1, 2)
    assert (st1["mode"], st1["in_mode"]) == ("incremental", "full")
    q_by_form = {q["FormId"]: q["FilterString"] for q in seen1}
    assert "FModifyDate>='2026-11-02 09:20:00'" in q_by_form["STK_MisDelivery"]
    assert "FModifyDate>='2026-08-01 00:00:00'" in q_by_form["STK_MISCELLANEOUS"]

    # 页面查询退废单据页签，TL 与 BF 均已自动入库且携带源单绑定信息
    dispose_docs = {d["no"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF"))}
    assert dispose_docs["QTRK-DUAL-TL"]["doc_type"] == "TL"
    assert dispose_docs["QTRK-DUAL-BF"]["doc_type"] == "BF"
    assert dispose_docs["QTRK-DUAL-BF"]["erp_bill_type"] == "报废品其他入库单"
    assert dispose_docs["QTRK-DUAL-BF"]["src_scope"] == "MANAGED"
    assert dispose_docs["QTRK-DUAL-BF"]["src_bill_nos"] == ["QTCK-DUAL-1"]
    assert org.ok(org.get("keeper", "/api/erp/docs/summary"))["return"] == 2

    status1 = org.ok(org.get("keeper", "/api/erp/docs/sync/status"))
    assert status1["watermark"] == "2026-11-02T09:45:00"
    assert status1["watermark_in"] == "2026-10-20T16:30:00"

    # 第二次增量同步：其他入库单按自身水位回退 10 分钟（16:20）拉取
    seen2 = []
    reader2 = _reader({"STK_MisDelivery": [], "STK_MISCELLANEOUS": []}, seen2)
    st2 = asyncio.run(_run_sync(reader2))
    assert (st2["mode"], st2["in_mode"]) == ("incremental", "incremental")
    q2_by_form = {q["FormId"]: q["FilterString"] for q in seen2}
    assert "FModifyDate>='2026-11-02 09:35:00'" in q2_by_form["STK_MisDelivery"]
    assert "FModifyDate>='2026-10-20 16:20:00'" in q2_by_form["STK_MISCELLANEOUS"]


def test_source_link_dynamic_history_recon_downstream_and_history_baseline(org, ref, monkeypatch):
    """端到端校验源单绑定、超出时间范围的历史源单按单自动补拉与动态同步闭环：
    1. 超出同步时间窗口的历史源领料单（QTCK-OLD-05，5 月）在拉取退废单时按单号自动补拉进本地（source='API_REF'），
       既支持双向穿透查看与历史台账总量核对，又不产生旧月份 LL_UNBOUND / BF_MISMATCH 虚假差异、不阻断月末关账、不进出库待绑队列；
    2. 窗口内领料单（QTCK-CUR-01）对应的报废入库单标记 MANAGED，对账差异自动关联领用行与持有人，且领用台账详情可反向穿透该退废单；
    3. 后续若放宽同步起始日期并重新同步（或绑定领用行），API_REF 历史源单动态晋升为 API / MANAGED，原退废单随之动态纳入对账池。
    """
    import io
    from openpyxl import Workbook
    from app import db as dbmod

    clock.set_now(datetime(2026, 11, 20, 10, 0))
    monkeypatch.setattr(settings, "k3_sync_start_date", "2026-08-20")
    req = make_req(org, ref, qty=10)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))

    # 1. 导入历史台账基线（含旧领料单 QTCK-OLD-05）
    wb = Workbook()
    ws = wb.active
    ws.append(["领料单号", "日期", "项目号", "客户代码", "物料编码", "物料名称", "规格", "单位", "领用数量", "领用人", "去向", "备注"])
    ws.append(["QTCK-OLD-05", "2026-05-22", "PDJ001", "", "M-CABLE", "室内光缆", "12芯", "米", 30, "组员甲一", "在用", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    imp = org.c.post(
        "/api/history/import",
        headers=org._h("keeper"),
        files={"file": ("hist.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert imp.status_code == 200

    # 2. 金蝶同步：窗口内 1 张领料单 + 2 张研发报废单（1 张挂当期源单，1 张挂 5 月超窗口历史源单 QTCK-OLD-05）
    old_out_row = [
        "QTCK-OLD-05", "2026-05-22T00:00:00", "C", "A", "历史研发领用", " ", "2026-05-22T10:00:00",
        "研发测试其他出库单", 527793, 1, "M-CABLE", 30.0, 2.5, "PDJ001", "", "", None,
    ]
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "LoginByAppSecret" in request.url.path:
            return httpx.Response(200, json={"LoginResultType": 1, "KDSVCSessionId": "sid-1"})
        q = json.loads(body["parameters"][0])
        seen.append(q)
        flt = q["FilterString"]
        if q["FormId"] == "STK_MisDelivery":
            if "FBillNo IN" in flt:
                return httpx.Response(200, json=[old_out_row] if "'QTCK-OLD-05'" in flt else [])
            rows = [
                _out("QTCK-CUR-01", 1, "M-CABLE", 10.0, note=req["no"], modified="2026-11-15T09:00:00", entry_id=6001),
            ]
            if "FModifyDate>='2026-05-01" in flt:
                rows.append(old_out_row)
            return httpx.Response(200, json=rows)
        if q["FormId"] == "STK_MISCELLANEOUS":
            return httpx.Response(200, json=[
                _in("QTRK-LIVE-01", 1, "M-CABLE", 2.0, bill_type="报废品其他入库单", modified="2026-11-18T10:00:00",
                    entry_id=7001, src_bill_type="STK_MisDelivery", src_bill_no="QTCK-CUR-01", src_entry_id=6001),
                _in("QTRK-HIST-01", 1, "M-CABLE", 5.0, bill_type="报废品其他入库单", modified="2026-11-19T10:00:00",
                    entry_id=7002, src_bill_type="STK_MisDelivery", src_bill_no="QTCK-OLD-05", src_entry_id=527793),
            ])
        return httpx.Response(200, json=[])

    async def _run_sync(full=False):
        client = k3cloud.K3Client("http://k3.test/k3cloud/", "acct", "user", "app", "secret",
                                  transport=httpx.MockTransport(handler))
        reader = k3cloud.K3CloudReader(client, use_org="100")
        try:
            async with dbmod.SessionLocal() as db:
                out = await doc_sync.sync_docs(db, full=full, reader=reader)
                await db.commit()
                return out
        finally:
            await reader.close()

    st = asyncio.run(_run_sync())
    assert (st["out_created"], st["ref_out_created"], st["in_created"], st["auto_bound"]) == (1, 1, 2, 1)

    # 3. 验证超窗口历史源单 QTCK-OLD-05 已按单号自动补拉入库（source='API_REF'），且不污染出库待绑队列
    issue_docs = {d["no"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB"))}
    assert set(issue_docs) == {"QTCK-CUR-01", "QTCK-OLD-05"}
    old_doc = issue_docs["QTCK-OLD-05"]
    assert old_doc["source"] == "API_REF" and old_doc["history_source_only"] is True
    assert old_doc["downstream_count"] == 1
    assert old_doc["lines"][0]["downstream_docs"][0]["doc_no"] == "QTRK-HIST-01"
    # 出库配单页 unbound_only=true 自动排除未绑定的 API_REF 历史补拉单
    assert org.ok(org.get("keeper", "/api/erp/docs?doc_type=LL&unbound_only=true")) == []
    # 历史台账总量核对因 QTCK-OLD-05 已补拉，立即显示一致（OK）
    hist_chk = org.ok(org.get("keeper", "/api/history/check"))
    assert hist_chk["summary"]["OK"] == 1 and hist_chk["rows"][0]["state"] == "OK"

    # 4. 签收当期领用行；确认领用台账详情可反向看到 QTRK-LIVE-01 且提示待核销 2
    line = org.ok(org.get("a1", "/api/lines"))[0]
    org.ok(org.post("a1", f"/api/lines/{line['id']}/sign", {"photos": [org.photo("a1")]}))
    detail = org.ok(org.get("a1", f"/api/lines/{line['id']}"))
    assert len(detail["erp_downstream_docs"]) == 1
    assert detail["erp_downstream_docs"][0]["doc_no"] == "QTRK-LIVE-01"
    assert detail["erp_downstream_unallocated"] == "2"

    # 5. 金蝶退废单据：QTRK-HIST-01 既保留 HISTORY 标记，又已解析出源单行号 #1 且 src_doc_synced=True（可直接点击跳转源单）
    dispose_docs = {d["no"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF"))}
    assert dispose_docs["QTRK-LIVE-01"]["src_scope"] == "MANAGED"
    assert dispose_docs["QTRK-LIVE-01"]["history_source_only"] is False
    assert dispose_docs["QTRK-LIVE-01"]["lines"][0]["src_line_no"] == 1
    assert dispose_docs["QTRK-LIVE-01"]["lines"][0]["src_ledger_lines"][0]["id"] == line["id"]
    assert dispose_docs["QTRK-HIST-01"]["src_scope"] == "HISTORY"
    assert dispose_docs["QTRK-HIST-01"]["history_source_only"] is True
    assert dispose_docs["QTRK-HIST-01"]["src_doc_synced"] is True
    assert dispose_docs["QTRK-HIST-01"]["lines"][0]["src_line_no"] == 1
    assert dispose_docs["QTRK-HIST-01"]["in_history_baseline"] is True
    assert [d["no"] for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&src_scope=HISTORY"))] == ["QTRK-HIST-01"]
    assert [d["no"] for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&q=QTCK-OLD-05"))] == ["QTRK-HIST-01"]
    issue_doc = issue_docs["QTCK-CUR-01"]
    assert issue_doc["downstream_count"] == 1
    assert issue_doc["lines"][0]["downstream_docs"][0]["doc_no"] == "QTRK-LIVE-01"

    # 6. 历史台账页自动关联 QTRK-HIST-01
    hist_res = org.ok(org.get("keeper", "/api/history?q=QTCK-OLD-05"))
    assert hist_res["rows"][0]["linked_dispose_docs"][0]["doc_no"] == "QTRK-HIST-01"

    # 7. 对账：只对在管单 QTRK-LIVE-01 产生 BF_MISMATCH（并定位到 line_id 与持有人），
    #    超窗口补拉的 QTCK-OLD-05（API_REF）与 QTRK-HIST-01 均免计虚假差异、不阻断关账
    org.ok(org.post("keeper", "/api/recon/run"))
    diffs = org.ok(org.get("fin", "/api/recon/diffs"))
    assert len(diffs) == 1
    assert diffs[0]["erp_doc_no"] == "QTRK-LIVE-01"
    assert diffs[0]["kind"] == "BF_MISMATCH"
    assert diffs[0]["line_id"] == line["id"]
    assert diffs[0]["src_bill_no"] == "QTCK-CUR-01"
    assert diffs[0]["holder"] == "组员甲一"
    sm = org.ok(org.get("fin", "/api/recon/summary"))
    assert sm["docs"] == 2 and sm["history_src_docs"] == 2  # QTCK-OLD-05 + QTRK-HIST-01
    pending_post = org.ok(org.get("keeper", "/api/erp/docs?erp_approved=1&posted=0&exclude_tz=true&exclude_history_src=true"))
    assert {d["no"] for d in pending_post} == {"QTCK-CUR-01", "QTRK-LIVE-01"}

    # 8. 完成 QTRK-LIVE-01 报废核销并过账后，11 月顺利关账（未被 5 月的 API_REF 或 QTRK-HIST-01 阻断）
    org.ok(org.post("a1", f"/api/lines/{line['id']}/scrap", {
        "mode": "WHOLE", "qty": 2, "reason": "F01", "box": "BOX-1", "photos": [org.photo("a1")],
    }))
    org.ok(org.post("keeper", "/api/scrap/batches/build"))
    batch = org.ok(org.get("keeper", "/api/scrap/batches"))[0]
    assert batch["suggested_docs"][0]["no"] == "QTRK-LIVE-01"
    org.ok(org.post("keeper", f"/api/scrap/batches/{batch['id']}/bind?erp_doc_id={dispose_docs['QTRK-LIVE-01']['id']}"))
    org.ok(org.post("keeper", "/api/erp/docs/posted-batch", {
        "doc_ids": [issue_doc["id"], dispose_docs["QTRK-LIVE-01"]["id"]],
        "posted": True,
    }))
    clock.set_now(datetime(2026, 12, 2, 10, 0))
    org.ok(org.post("fin", "/api/recon/close/2026-11"))

    # 9. 动态晋升验证：将同步起始日期放宽至 2026-05-01 并重新全量同步，
    #    QTCK-OLD-05 动态由 API_REF 晋升为 API，QTRK-HIST-01 立即动态翻转为 MANAGED 并进入对账池
    monkeypatch.setattr(settings, "k3_sync_start_date", "2026-05-01")
    st2 = asyncio.run(_run_sync(full=True))
    assert st2["out_updated"] == 1
    org.ok(org.post("keeper", "/api/recon/run"))
    issue_after = {d["no"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB"))}
    assert issue_after["QTCK-OLD-05"]["source"] == "API" and issue_after["QTCK-OLD-05"]["history_source_only"] is False
    dispose_after = {d["no"]: d for d in org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF"))}
    assert dispose_after["QTRK-HIST-01"]["src_scope"] == "MANAGED"
    assert dispose_after["QTRK-HIST-01"]["history_source_only"] is False
    diffs_after = [d for d in org.ok(org.get("fin", "/api/recon/diffs")) if d["diff"] != "0"]
    assert any(d["erp_doc_no"] == "QTRK-HIST-01" and d["kind"] == "BF_MISMATCH" for d in diffs_after)


def test_fetch_one_auto_syncs_missing_out_of_window_source_ll_bill(org, ref, monkeypatch):
    """按单号手工取回退废单时，若其源领料单超出同步窗口尚未入库，系统自动按单号补拉源领料单并打通双向关联。"""
    for k in ("k3_server_url", "k3_acct_id", "k3_username", "k3_app_id", "k3_app_secret"):
        monkeypatch.setattr(settings, k, "x")
    monkeypatch.setattr(settings, "k3_sync_start_date", "2026-08-20")
    seen = []
    old_out = [
        "QTCK-ADT-26050952", "2026-05-22T00:00:00", "C", "A", "免费样品", " ", "2026-05-22T10:00:00",
        "研发测试其他出库单", 527793, 1, "M-CABLE", 300.0, 2.5, "PDJ001", "", "", None,
    ]
    bf_in = _in(
        "QTRK2612076675", 1, "M-CABLE", 15.0, bill_type="报废品其他入库单", modified="2026-11-11T10:00:00",
        entry_id=231250, src_bill_type="STK_MisDelivery", src_bill_no="QTCK-ADT-26050952", src_entry_id=527793,
    )
    monkeypatch.setattr(
        doc_sync,
        "make_reader",
        lambda: _reader({"STK_MISCELLANEOUS": [bf_in], "STK_MisDelivery": [old_out]}, seen),
    )

    doc = org.ok(org.post("keeper", "/api/erp/docs/fetch", {"no": "QTRK2612076675", "doc_type": "BF"}))
    assert doc["no"] == "QTRK2612076675"
    assert doc["src_scope"] == "HISTORY" and doc["src_doc_synced"] is True
    assert doc["lines"][0]["src_bill_no"] == "QTCK-ADT-26050952" and doc["lines"][0]["src_line_no"] == 1

    ll_docs = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&q=QTCK-ADT-26050952"))
    assert len(ll_docs) == 1
    assert ll_docs[0]["source"] == "API_REF" and ll_docs[0]["downstream_count"] == 1
    assert ll_docs[0]["lines"][0]["downstream_docs"][0]["doc_no"] == "QTRK2612076675"


def test_source_link_prioritizes_same_source_allocation_over_fifo(org, ref):
    """退库分摊时，若退料单带源单绑定（src_bill_no / src_entry_id），即使选了更早的其他领料单事件，也优先同源分摊。"""
    req_a = make_req(org, ref, qty=5)
    org.ok(org.post("lead_a", f"/api/requisitions/{req_a['id']}/decide", {"approve": True}))
    req_b = make_req(org, ref, who="a2", qty=5)
    org.ok(org.post("lead_a", f"/api/requisitions/{req_b['id']}/decide", {"approve": True}))

    doc_a = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "QTCK-SRC-A", "doc_type": "LL", "doc_date": "2026-11-02",
        "lines": [{"material_code": "M-CABLE", "qty": 5, "erp_entry_id": 8001}],
    }))
    doc_b = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "QTCK-SRC-B", "doc_type": "LL", "doc_date": "2026-11-02",
        "lines": [{"material_code": "M-CABLE", "qty": 5, "erp_entry_id": 8002}],
    }))
    org.ok(org.post("keeper", f"/api/requisitions/{req_a['id']}/issue-claim"))
    line_a = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req_a["items"][0]["id"], "erp_line_id": doc_a["lines"][0]["id"],
    }))
    org.ok(org.post("keeper", f"/api/requisitions/{req_b['id']}/issue-claim"))
    line_b = org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": req_b["items"][0]["id"], "erp_line_id": doc_b["lines"][0]["id"],
    }))
    org.ok(org.post("a1", f"/api/lines/{line_a['id']}/sign", {"photos": [org.photo("a1")]}))
    org.ok(org.post("a2", f"/api/lines/{line_b['id']}/sign", {"photos": [org.photo("a2")]}))

    # a1 先退（时间更早），a2 后退
    org.ok(org.post("a1", f"/api/lines/{line_a['id']}/return", {"qty": 3}))
    org.ok(org.post("a2", f"/api/lines/{line_b['id']}/return", {"qty": 3}))
    pending = {r["source_doc"]: r for r in org.ok(org.get("keeper", "/api/returns/pending"))}
    assert pending["QTCK-SRC-B"]["source_erp_entry_id"] == 8002

    # 退料单明确指向 QTCK-SRC-B（分录 8002），数量 3；同时勾选两条退库事件，应优先核销 a2 的同源退库
    tl_b = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "QTRK-SRC-B", "doc_type": "TL", "doc_date": "2026-11-03",
        "lines": [{
            "material_code": "M-CABLE", "qty": 3,
            "src_bill_type": "STK_MisDelivery", "src_bill_no": "QTCK-SRC-B", "src_entry_id": 8002,
        }],
    }))
    res = org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": tl_b["id"],
        "event_ids": [pending["QTCK-SRC-A"]["event_id"], pending["QTCK-SRC-B"]["event_id"]],
    }))
    assert res["allocations"] == 1 and res["source_matched"] == 1 and res["cross_doc"] is False
    # 剩下的待分摊退库应是更早的 QTCK-SRC-A，而非同源的 QTCK-SRC-B
    rem = org.ok(org.get("keeper", "/api/returns/pending"))
    assert [r["source_doc"] for r in rem] == ["QTCK-SRC-A"]


def test_closed_month_allows_link_metadata_backfill_only(org, ref):
    """已关账月份允许无损回填之前为空的源单/分录内码元数据，但修改数量仍被关账硬锁拦截。"""
    from app import db as dbmod
    from sqlalchemy import select
    from app.db.models import ErpDoc, ErpLine

    doc = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "QTCK-CLOSED-META", "doc_type": "LL", "doc_date": "2026-11-05",
        "lines": [{"material_code": "M-CABLE", "qty": 5}],
    }))
    # 用调整单平掉并过账，然后关 11 月
    tz = org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "TZ-CLOSED-META", "doc_type": "TZ", "doc_date": "2026-11-06",
        "ref_doc_no": "QTCK-CLOSED-META",
        "lines": [{"material_code": "M-CABLE", "qty": -5, "ref_line_no": 1}],
    }))
    org.ok(org.post("fin", f"/api/erp/docs/{tz['id']}/finance-approve"))
    org.ok(org.post("keeper", f"/api/erp/docs/{doc['id']}/posted?posted=true"))
    clock.set_now(datetime(2026, 12, 2, 10, 0))
    org.ok(org.post("fin", "/api/recon/close/2026-11"))

    async def _apply(row):
        async with dbmod.SessionLocal() as db:
            st = await doc_sync.apply_docs(db, [row])
            await db.commit()
            return st

    # 仅补齐 erp_entry_id（原为 None），不改数量/状态/备注 → 允许回填
    st_ok = asyncio.run(_apply({
        "no": "QTCK-CLOSED-META", "doc_type": "LL", "doc_date": "2026-11-05",
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"line_no": 1, "material_code": "M-CABLE", "qty": 5, "erp_entry_id": 9901}],
    }))
    assert st_ok["updated"] == 1 and not st_ok["errors"]

    # 改数量 → 仍被已关账拦截
    st_bad = asyncio.run(_apply({
        "no": "QTCK-CLOSED-META", "doc_type": "LL", "doc_date": "2026-11-05",
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"line_no": 1, "material_code": "M-CABLE", "qty": 6, "erp_entry_id": 9901}],
    }))
    assert st_bad["updated"] == 0 and "已关账" in st_bad["errors"][0]


def test_erp_docs_pagination_and_scope_slice(org, ref):
    """验证 /api/erp/docs 分页模式默认 500 条、准确返回 total/page/page_size/items，且兼容旧列表返回与源单归属筛选分页。"""
    for i in range(1, 6):
        org.ok(org.post("keeper", "/api/erp/docs", {
            "no": f"LL-PG-{i:02d}", "doc_type": "LL", "doc_date": "2026-11-10",
            "lines": [{"material_code": "M-CABLE", "qty": i}],
        }))

    # 1. 不传 page：保持旧列表结构（按 id 倒序）
    raw_list = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB"))
    assert isinstance(raw_list, list) and len(raw_list) == 5
    assert [d["no"] for d in raw_list] == ["LL-PG-05", "LL-PG-04", "LL-PG-03", "LL-PG-02", "LL-PG-01"]

    # 2. 传 page=1（不传 page_size）：默认每页 500 条
    p_def = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&page=1"))
    assert p_def["page"] == 1 and p_def["page_size"] == 500 and p_def["total"] == 5
    assert [d["no"] for d in p_def["items"]] == ["LL-PG-05", "LL-PG-04", "LL-PG-03", "LL-PG-02", "LL-PG-01"]

    # 3. 按 page_size=2 翻页：三页不重不漏
    p1 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&page=1&page_size=2"))
    p2 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&page=2&page_size=2"))
    p3 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=LL,AB&page=3&page_size=2"))
    assert (p1["total"], p2["total"], p3["total"]) == (5, 5, 5)
    assert [d["no"] for d in p1["items"]] == ["LL-PG-05", "LL-PG-04"]
    assert [d["no"] for d in p2["items"]] == ["LL-PG-03", "LL-PG-02"]
    assert [d["no"] for d in p3["items"]] == ["LL-PG-01"]

    # 4. 退废单据带 src_scope 筛选分页：在管源单 3 张 + 历史源单 1 张
    for i in range(1, 4):
        org.ok(org.post("keeper", "/api/erp/docs", {
            "no": f"TL-PG-M{i}", "doc_type": "TL", "doc_date": "2026-11-12",
            "lines": [{
                "material_code": "M-CABLE", "qty": 1,
                "src_bill_type": "STK_MisDelivery", "src_bill_no": f"LL-PG-{i:02d}",
            }],
        }))
    org.ok(org.post("keeper", "/api/erp/docs", {
        "no": "BF-PG-H1", "doc_type": "BF", "doc_date": "2026-11-12",
        "lines": [{
            "material_code": "M-CABLE", "qty": 1,
            "src_bill_type": "STK_MisDelivery", "src_bill_no": "LL-OLD-999",
        }],
    }))
    m1 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&src_scope=MANAGED&page=1&page_size=2"))
    m2 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&src_scope=MANAGED&page=2&page_size=2"))
    h1 = org.ok(org.get("keeper", "/api/erp/docs?doc_types=TL,BF&src_scope=HISTORY&page=1&page_size=2"))
    assert m1["total"] == 3 and [d["no"] for d in m1["items"]] == ["TL-PG-M3", "TL-PG-M2"]
    assert m2["total"] == 3 and [d["no"] for d in m2["items"]] == ["TL-PG-M1"]
    assert h1["total"] == 1 and [d["no"] for d in h1["items"]] == ["BF-PG-H1"]

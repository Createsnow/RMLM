"""单据级对账、领料对账员范围隔离、三方核对（单对单/物料编码/数量）与财务逐单/月度关账测试。"""
import asyncio
from datetime import datetime

from sqlalchemy import select

from app import db as dbmod
from app.core import clock
from app.core.security import hash_password
from app.db.models import ErpDoc, ErpLine, Material, User

from .conftest import PW
from .helpers import close_all_recon_docs, erp_doc, issue, make_req


def _todos(org, who, kind):
    return [t for t in org.ok(org.get(who, "/api/todos")) if t["kind"] == kind]


def test_keeper_scope_isolation_and_unclaimed_pool(org, ref):
    """领料对账员仅看自己经手的单据 + 公共待认领池；关账复核员看到全部单据。"""
    head_id = ref.user("head")

    async def _add_keeper2() -> None:
        async with dbmod.SessionLocal() as db:
            db.add(User(username="keeper2", name="领料对账员二", roles="USER,KEEPER",
                        manager_id=head_id, password_hash=hash_password(PW)))
            await db.commit()

    asyncio.run(_add_keeper2())
    ln1 = issue(org, ref, who="a1", approver="lead_a", keeper="keeper", qty=10)
    ln2 = issue(org, ref, who="b1", approver="lead_b", keeper="keeper2", qty=6)

    # 模拟一张由金蝶同步拉取、尚未绑定且无人工经手人的出库单（落入公共待认领池）
    async def _seed_synced_unclaimed() -> str:
        async with dbmod.SessionLocal() as db:
            mat = await db.scalar(select(Material).where(Material.code == "M-CABLE"))
            doc = ErpDoc(
                no="QTCK-SYNC-POOL-1",
                doc_type="LL",
                doc_date=clock.today(),
                source="API",
                erp_doc_status="C",
                erp_cancel_status="A",
            )
            doc.lines.append(ErpLine(line_no=1, material_id=mat.id, qty=4))
            db.add(doc)
            await db.commit()
            return doc.no

    pool_no = asyncio.run(_seed_synced_unclaimed())

    # keeper 默认仅见自己经手的单据，看不到 keeper2 的单据和公共池单据
    k1_mine = org.ok(org.get("keeper", "/api/recon/docs"))
    assert {d["erp_doc_no"] for d in k1_mine} == {ln1["_doc"]["no"]}
    # 即使显式传 scope=all，领料对账员也无法越权看全量
    k1_try_all = org.ok(org.get("keeper", "/api/recon/docs?scope=all"))
    assert {d["erp_doc_no"] for d in k1_try_all} == {ln1["_doc"]["no"]}

    k2_mine = org.ok(org.get("keeper2", "/api/recon/docs"))
    assert {d["erp_doc_no"] for d in k2_mine} == {ln2["_doc"]["no"]}

    # keeper 不能确认 keeper2 的单据
    k2_doc = k2_mine[0]
    assert org.post("keeper", f"/api/recon/docs/{k2_doc['id']}/confirm").status_code == 403

    # 公共待认领池：两位领料对账员均可见；keeper 认领后转入 keeper 名下并从公共池消失
    pool_list = org.ok(org.get("keeper", "/api/recon/docs?scope=unclaimed"))
    assert {d["erp_doc_no"] for d in pool_list} == {pool_no}
    pool_rec = pool_list[0]
    assert pool_rec["can_claim"] is True

    org.ok(org.post("keeper", f"/api/recon/docs/{pool_rec['id']}/claim"))
    assert org.ok(org.get("keeper2", "/api/recon/docs?scope=unclaimed")) == []
    assert {d["erp_doc_no"] for d in org.ok(org.get("keeper", "/api/recon/docs"))} == {ln1["_doc"]["no"], pool_no}
    # 已被 keeper 认领后，keeper2 不可重复认领
    assert org.post("keeper2", f"/api/recon/docs/{pool_rec['id']}/claim").status_code == 400

    # 关账复核员可查看全部 3 张单据
    fin_all = org.ok(org.get("fin", "/api/recon/docs"))
    assert {d["erp_doc_no"] for d in fin_all} == {ln1["_doc"]["no"], ln2["_doc"]["no"], pool_no}


def test_doc_to_doc_source_material_and_three_way_checks(org, ref):
    """覆盖单对单源单校验、单下物料编码对物料编码、数量三方对照与全链时间信息。"""
    p = org.photo("a1")

    # 1. MATCHED：出库 10 → 耗用 4 + 良品退库 3 + 报废退库 3 → 一张源单匹配的 TL(6) 统一核销
    ln_ok = issue(org, ref, qty=10)
    org.ok(org.post("a1", f"/api/lines/{ln_ok['id']}/consume", {"qty": 4, "dest": "D01", "ship_no": "S-1", "photos": [p]}))
    org.ok(org.post("a1", f"/api/lines/{ln_ok['id']}/return", {"qty": 3}))
    org.ok(org.post("a1", f"/api/lines/{ln_ok['id']}/scrap", {"mode": "WHOLE", "qty": 3, "reason": "F01", "photos": [p]}))

    # 未挂退库单前 → RETURN_NO_DOC
    rec_before = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ln_ok["_doc"]["no"])
    assert rec_before["check_status"] == "RETURN_NO_DOC" and rec_before["qty_ok"] is False

    # 挂源单一致的退库单（其他入库单 TL）并统一核销良品 + 报废
    pending_evs = org.ok(org.get("keeper", "/api/returns/pending"))
    tl_ok = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 6, "src_bill_no": ln_ok["_doc"]["no"]}])
    org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": tl_ok["id"],
        "event_ids": [e["event_id"] for e in pending_evs],
    }))

    rec_ok = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ln_ok["_doc"]["no"])
    assert rec_ok["check_status"] == "MATCHED"
    assert rec_ok["src_ok"] is True and rec_ok["mat_ok"] is True and rec_ok["qty_ok"] is True
    assert rec_ok["issue_count"] == 0
    assert rec_ok["totals"] == {
        "out_qty": "10", "consumed_qty": "4", "reg_return_qty": "6",
        "in_qty": "6", "out_minus_in": "4", "balance_qty": "0",
    }
    assert len(rec_ok["in_docs"]) == 1
    assert rec_ok["in_docs"][0]["link_status"] == "MATCH" and rec_ok["in_docs"][0]["src_matched"] is True
    m_row = rec_ok["materials"][0]
    assert m_row["material_code"] == "M-CABLE"
    assert m_row["reg_good_return_qty"] == "3" and m_row["reg_scrap_return_qty"] == "3"
    assert m_row["in_qty"] == "6" and m_row["balance_qty"] == "0" and m_row["status"] == "MATCHED"
    # 完整时间链字段齐备
    for k in ("req_created_at", "req_approved_at", "out_doc_date", "bound_at", "signed_at", "return_event_at", "latest_in_doc_date", "allocated_at"):
        assert rec_ok["times"][k], f"missing time {k}"

    # 2. IN_USE：出库 8 耗用 3 尚有结存 5
    ln_use = issue(org, ref, qty=8)
    org.ok(org.post("a1", f"/api/lines/{ln_use['id']}/consume", {"qty": 3, "dest": "D01", "ship_no": "S-2", "photos": [p]}))
    rec_use = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ln_use["_doc"]["no"])
    assert rec_use["check_status"] == "IN_USE" and rec_use["issue_count"] == 0

    # 3. SRC_MISMATCH：退库单源单号指向别的单据却被核销到本出库单
    ln_src = issue(org, ref, qty=5)
    org.ok(org.post("a1", f"/api/lines/{ln_src['id']}/return", {"qty": 5}))
    ev_src = [e for e in org.ok(org.get("keeper", "/api/returns/pending")) if e["line_id"] == ln_src["id"]]
    tl_wrong_src = erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 5, "src_bill_no": "QTCK-WRONG-SRC"}])
    org.ok(org.post("keeper", "/api/returns/allocate", {
        "erp_doc_id": tl_wrong_src["id"],
        "event_ids": [ev_src[0]["event_id"]],
    }))
    rec_src = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ln_src["_doc"]["no"])
    assert rec_src["check_status"] == "SRC_MISMATCH" and rec_src["src_ok"] is False
    assert rec_src["in_docs"][0]["link_status"] == "SRC_MISMATCH"

    # 4. MAT_MISMATCH：退库单源单指向本出库单，但物料编码不在本出库单内
    ln_mat = issue(org, ref, material="M-CABLE", qty=4)
    erp_doc(org, "TL", [{"material_code": "M-MPO", "qty": 1, "src_bill_no": ln_mat["_doc"]["no"]}])
    rec_mat = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ln_mat["_doc"]["no"])
    assert rec_mat["check_status"] == "MAT_MISMATCH" and rec_mat["mat_ok"] is False
    mpo_row = next(m for m in rec_mat["materials"] if m["material_code"] == "M-MPO")
    assert mpo_row["in_out_doc"] is False and mpo_row["status"] == "MAT_MISMATCH"

    # 5. OVER_RETURN：退库单源单指向本出库单，但退库量 > 出库量
    ln_over = issue(org, ref, material="M-CABLE", qty=4)
    erp_doc(org, "TL", [{"material_code": "M-CABLE", "qty": 6, "src_bill_no": ln_over["_doc"]["no"]}])
    rec_over = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ln_over["_doc"]["no"])
    assert rec_over["check_status"] == "OVER_RETURN" and rec_over["qty_ok"] is False


def test_confirm_finance_autonomous_close_reopen_and_monthly_close(org, ref):
    """领料对账员确认对账 → 关账复核员自主逐单/批量关账（不硬拦合理差异）→ 退回重对 → 月末总关账硬锁。"""
    ln_ok = issue(org, ref, qty=5)
    # 制造一张未绑定的异常单据（领料对账员手工录入）
    ll_err = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 3}])

    # 1. 领料对账员不能关账；可确认对账并流转给财务
    fin_docs = {d["erp_doc_no"]: d for d in org.ok(org.get("fin", "/api/recon/docs"))}
    rec_ok = fin_docs[ln_ok["_doc"]["no"]]
    rec_err = fin_docs[ll_err["no"]]

    assert org.post("keeper", f"/api/recon/docs/{rec_ok['id']}/close").status_code == 403
    assert any(t["kind"] == "RECON_CONFIRM" and t["ref_id"] == rec_err["id"] for t in _todos(org, "keeper", "RECON_CONFIRM"))

    org.ok(org.post("keeper", f"/api/recon/docs/{rec_err['id']}/confirm", {"note": "跨月补绑，经核实无误"}))
    assert not any(t["ref_id"] == rec_err["id"] for t in _todos(org, "keeper", "RECON_CONFIRM"))
    assert any(t["ref_id"] == rec_err["id"] for t in _todos(org, "fin", "RECON_CLOSE"))

    # 领料对账员可在财务关账前撤回确认，再重新确认
    org.ok(org.post("keeper", f"/api/recon/docs/{rec_err['id']}/unconfirm"))
    assert not any(t["ref_id"] == rec_err["id"] for t in _todos(org, "fin", "RECON_CLOSE"))
    org.ok(org.post("keeper", f"/api/recon/docs/{rec_err['id']}/confirm", {"note": "再次确认"}))

    # 2. 关账复核员可退回重对
    org.ok(org.post("fin", f"/api/recon/docs/{rec_err['id']}/reopen", {"note": "请补充说明"}))
    after_reopen = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["id"] == rec_err["id"])
    assert after_reopen["state"] == "PENDING" and after_reopen["close_note"] == "请补充说明"

    # 3. 关账复核员自主决定对存在异常的单据直接关账（不硬拦截）
    org.ok(org.post("fin", f"/api/recon/docs/{rec_err['id']}/close", {"note": "财务核实情况属实，同意关账"}))
    after_close = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["id"] == rec_err["id"])
    assert after_close["state"] == "CLOSED" and after_close["closed_by"] == "关账复核员"

    # 4. 月末总关账强校验：还有一张单据未关账时拦截；全部逐单关账后允许月结
    clock.set_now(datetime(2026, 12, 2, 10, 0))
    assert org.post("keeper", "/api/recon/close/2026-11").status_code == 403
    r_block = org.post("fin", "/api/recon/close/2026-11")
    assert r_block.status_code == 400 and "未逐单关账" in r_block.json()["detail"]

    close_all_recon_docs(org, period="2026-11")
    org.ok(org.post("fin", "/api/recon/close/2026-11"))

    # 月度关账后不可撤销单据关账、不可再录 11 月单据
    r_reopen = org.post("fin", f"/api/recon/docs/{rec_err['id']}/reopen")
    assert r_reopen.status_code == 400 and "关账" in r_reopen.json()["detail"]
    r_doc = org.post("keeper", "/api/erp/docs", {
        "no": "LL-NOV-LOCKED", "doc_type": "LL", "doc_date": "2026-11-20",
        "erp_doc_status": "C", "erp_cancel_status": "A",
        "lines": [{"material_code": "M-CABLE", "qty": 1}],
    })
    assert r_doc.status_code == 400 and "关账" in r_doc.json()["detail"]

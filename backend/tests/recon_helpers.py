"""对账测试共用单据。"""
import asyncio

from sqlalchemy import select

from app import db as dbmod
from app.db.models import DocRecon, ErpDoc, LedgerLine, Requisition

from .helpers import erp_doc, issue, make_req


def partial_issue(org, ref, keeper="keeper", qty=5):
    """整单已纳入，第一项已配单，第二项仍待绑定。"""
    req = make_req(org, ref, qty=3)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post(keeper, f"/api/requisitions/{req['id']}/issue-claim"))
    doc = erp_doc(org, "LL", [
        {"material_code": "M-CABLE", "qty": 3},
        {"material_code": "M-MPO", "qty": qty},
    ], who=keeper)
    doc["_req"] = req
    doc["_line"] = org.ok(org.post(keeper, "/api/erp/bind", {
        "req_item_id": req["items"][0]["id"], "erp_line_id": doc["lines"][0]["id"],
        "expected_qty": doc["lines"][0]["qty"],
    }))
    return doc


def make_pool_doc(org, ref):
    """模拟历史自动配单后已有申请绑定，但没有经手人、认领人的在管单据。"""
    line = issue(org, ref, qty=4, sign=False)
    doc_id = line["_doc"]["id"]

    async def clear_handlers():
        async with dbmod.SessionLocal() as db:
            doc = await db.get(ErpDoc, doc_id)
            doc.source = "API"
            doc.created_by = None
            req = await db.get(Requisition, line["_req"]["id"])
            req.issue_claimed_by = req.issue_claimed_at = None
            root = await db.get(LedgerLine, line["id"])
            root.issued_by = None
            rec = await db.scalar(select(DocRecon).where(DocRecon.erp_doc_id == doc_id))
            rec.owner_id = None
            await db.commit()

    asyncio.run(clear_handlers())
    return line["_doc"]

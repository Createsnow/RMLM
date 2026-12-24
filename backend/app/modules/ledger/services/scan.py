"""扫码统一识别（蓝图 3.1：扫码为主、选单为备，两条路进同一套校验）。

一个入口依次识别：物料码 → ERP 单据号 → 库位码 → 申请号 → 仓储系统里的条码（实时查询，放最后，免得每次扫单号都调仓储）。
- 已绑定的物料码：直接带出该行；已拆分替换（B4）的旧码拒绝，提示扫新码。
- 中台还没有、仓储系统里有的条码：列出本人名下同物料、待签收的行（有出库单号时按单号对），点开后带着这个码签收。
- ERP 单据号（选单号路径）：列出该单各行对应的领用行；可逐行签收（/lines/{id}/sign），
  一人领整单时也可整单批量签收（/lines/batch-sign，2026-11 业务确认），两条路同一套校验。
- 库位码：列出放在该库位 / 工位 / 报废箱的在制行。
- 申请号：返回申请 id，由前端打开申请详情（详情接口自带权限校验）。
"""
from collections.abc import Awaitable, Callable
import inspect

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core.errors import BizError, forbid
from ....db.models import DocAlloc, ErpDoc, ErpLine, Event, LedgerLine, Location, Material, MaterialCode, Requisition, User
from ....platform import wms
from ....platform.common import D, qs
from ....platform.policies import can_view_line, is_admin
from . import ledger

LineFormatter = Callable[[AsyncSession, LedgerLine, User, object], dict | Awaitable[dict]]


def _default_line(db: AsyncSession, line: LedgerLine, viewer: User, c) -> dict:
    return {"id": line.id, "code": line.code, "signed": line.signed, "balance": qs(c.balance)}


async def _brief(db: AsyncSession, viewer: User, line: LedgerLine, c, format_line: LineFormatter | None = None) -> dict:
    res = (format_line or _default_line)(db, line, viewer, c)
    d = await res if inspect.isawaitable(res) else res
    d["can_sign"] = (
        not line.signed and (line.holder_id == viewer.id or is_admin(viewer))
        and not line.locked and not line.voided and not d.get("sign_mismatch")
    )
    return d


async def resolve(db: AsyncSession, viewer: User, raw: str, format_line: LineFormatter | None = None) -> dict:
    code = (raw or "").strip()
    if not code:
        raise BizError("请扫描或输入物料码 / 单据号")

    # 1. 物料码（当前有效码）
    line = await db.scalar(select(LedgerLine).where(LedgerLine.code == code))
    if line is not None and await db.scalar(select(MaterialCode.id).where(MaterialCode.code == code,
                                                                          MaterialCode.replaced.is_(True))):
        raise BizError(f"物料码 {code} 已拆分替换（B4），不能再扫；请扫新码")
    if line is not None:
        if not await can_view_line(db, viewer, line):
            raise forbid("无权查看该物料")
        return {"kind": "line", "code": code, "line_id": line.id}
    mc = await db.scalar(select(MaterialCode).where(MaterialCode.code == code))
    if mc is not None:
        raise BizError(f"物料码 {code} 已拆分替换（B4），不能再扫；请扫新码")

    # 2. ERP 单据号（选单号）
    doc = await db.scalar(select(ErpDoc).where(ErpDoc.no == code))
    if doc is not None:
        return await _doc(db, viewer, doc, format_line=format_line)

    # 3. 库位码
    loc = await db.scalar(select(Location).where(Location.code == code))
    if loc is not None:
        cand_lines = (await db.scalars(select(LedgerLine).where(LedgerLine.location_id == loc.id,
                                                                LedgerLine.voided.is_(False)))).all()
        lines = [l for l in cand_lines if await can_view_line(db, viewer, l)]
        calcs = await ledger.load(db, lines)
        rows = [await _brief(db, viewer, l, calcs[l.id], format_line) for l in lines if calcs[l.id].balance > 0]
        return {"kind": "location", "code": code,
                "location": {"id": loc.id, "code": loc.code, "name": loc.name, "kind": loc.kind}, "lines": rows}

    # 4. 申请号
    req = await db.scalar(select(Requisition).where(Requisition.no == code))
    if req is not None:
        return {"kind": "req", "code": code, "req_id": req.id}

    # 5. 仓储系统里的条码（还没签收绑定）
    if wms.enabled():
        bc = await wms.lookup(code)
        if bc is not None:
            return await _wms(db, viewer, bc, format_line=format_line)

    raise BizError(f"未识别的码：{code}（不是物料码、ERP 单据号、库位码或申请号）")


async def _doc(db: AsyncSession, viewer: User, doc: ErpDoc, format_line: LineFormatter | None = None) -> dict:
    doc_lines = list((await db.scalars(select(ErpLine).where(ErpLine.doc_id == doc.id).order_by(ErpLine.line_no))).all())
    mats = {m.id: m for m in (await db.scalars(select(Material).where(
        Material.id.in_({ln.material_id for ln in doc_lines} or {0})))).all()}
    rows, hidden = [], 0
    lines_by_erp: dict[int, list[LedgerLine]] = {}
    if doc.doc_type in ("LL", "AB"):
        for l in (await db.scalars(select(LedgerLine).where(LedgerLine.erp_line_id.in_([ln.id for ln in doc_lines] or [0])))).all():
            lines_by_erp.setdefault(l.erp_line_id, []).append(l)
    else:
        # 退料 / 报废单：通过分摊找到对应的领用行
        q = (select(DocAlloc.erp_line_id, Event.line_id).join(Event, Event.id == DocAlloc.event_id)
             .where(DocAlloc.erp_line_id.in_([ln.id for ln in doc_lines] or [0])))
        for erp_line_id, line_id in (await db.execute(q)).all():
            l = await db.get(LedgerLine, line_id)
            if l and l not in lines_by_erp.get(erp_line_id, []):
                lines_by_erp.setdefault(erp_line_id, []).append(l)
    all_lines = [l for ls in lines_by_erp.values() for l in ls]
    calcs = await ledger.load(db, all_lines)
    for ln in doc_lines:
        m = mats.get(ln.material_id)
        visible = []
        for l in lines_by_erp.get(ln.id, []):
            if await can_view_line(db, viewer, l):
                visible.append(await _brief(db, viewer, l, calcs[l.id], format_line))
            else:
                hidden += 1
        rows.append({"line_no": ln.line_no, "material_code": m.code if m else None, "material": m.name if m else None,
                     "unit": m.unit if m else None, "qty": qs(ln.qty), "lines": visible})
    return {"kind": "doc", "code": doc.no,
            "doc": {"id": doc.id, "no": doc.no, "doc_type": doc.doc_type, "doc_date": doc.doc_date.isoformat(),
                    "erp_approved": doc.erp_approved,
                    "erp_doc_status": doc.erp_doc_status, "erp_cancel_status": doc.erp_cancel_status},
            "rows": rows, "hidden": hidden, "sign_needs_codes": wms.enabled(),
            "to_sign": sum(1 for r in rows for l in r["lines"] if l["can_sign"])}


async def _wms(db: AsyncSession, viewer: User, bc, format_line: LineFormatter | None = None) -> dict:
    """仓储条码还没在中台签收：找本人名下同物料、待签收的行。"""
    m = await db.scalar(select(Material).where(Material.code == bc.material_code))
    info = {**bc.as_dict(), "code": bc.barcode, "material": m.name if m else None}
    cands = []
    if m is not None and bc.status == wms.OUTBOUND:
        q = select(LedgerLine).where(LedgerLine.material_id == m.id, LedgerLine.voided.is_(False),
                                     LedgerLine.signed.is_(False))
        if is_admin(viewer):
            q = q.order_by(LedgerLine.holder_id != viewer.id, LedgerLine.id)
        else:
            q = q.where(LedgerLine.holder_id == viewer.id).order_by(LedgerLine.id)
        lines = list((await db.scalars(q)).all())
        if bc.out_doc_no:
            docs = {
                l.id: await db.scalar(select(ErpDoc.no).join(ErpLine, ErpLine.doc_id == ErpDoc.id).where(ErpLine.id == l.erp_line_id))
                for l in lines if l.erp_line_id
            }
            lines = [l for l in lines if docs.get(l.id) == bc.out_doc_no]
        calcs = await ledger.load(db, lines)
        for l in lines:
            d = await _brief(db, viewer, l, calcs[l.id], format_line)
            if d.get("sign_mismatch"):
                continue
            d["action"] = "sign"
            d["qty_match"] = D(bc.qty) == D(l.qty)
            cands.append(d)
    return {"kind": "wms", "code": bc.barcode, "wms": info, "candidates": cands}

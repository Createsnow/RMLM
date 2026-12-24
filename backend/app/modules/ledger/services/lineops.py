"""领用行上的全部动作。每个动作 = 校验 + 追加一条事件（只增不改）。"""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....core import clock
from ....core.dicts import HOLD_DESTS, OUT_DESTS, USE_DESTS
from ....core.errors import BizError, forbid
from ....db.models import ErpDoc, ErpLine, Event, LedgerLine, Location, Material, MaterialCode, Project, Todo, User
from ....platform import wms
from ....platform.common import D, add_months, add_todo, close_todo, close_todos, dict_codes, new_code, new_line_no, notify, qs, users_with_role
from ....platform.hooks import register_manager_changed_hook
from ....platform.policies import active_delegates, default_approver, has_perm, is_admin, proxy_check, require_perm, roles_with_perm
from ....platform.queries import period_closed
from . import ledger


def _require_photos(photos: list[int] | None, what: str) -> list[int]:
    if not photos:
        raise BizError(f"{what}必须拍照留证")
    return photos


async def _guard(db: AsyncSession, line: LedgerLine, need_signed: bool = True) -> None:
    # 锁住这条领用行再校验结存：同一行的两个动作同时提交时（如两台手机同时扣料），
    # 后到的一方等前一方提交后再读结存，避免两边都按旧结存通过、结存被扣成负数
    await db.refresh(line, with_for_update=True)
    if line.voided:
        raise BizError("该行已作废")
    if line.locked:
        raise BizError(f"该行已锁定（{line.lock_reason or '结存异常'}），请联系系统管理员处理")
    if need_signed and not line.signed:
        raise BizError("该行尚未签收")


async def _event(db: AsyncSession, line: LedgerLine, etype: str, op: User, is_proxy: bool = False, **kw) -> Event:
    e = Event(line_id=line.id, code=line.code, etype=etype, operator_id=op.id,
              holder_id=line.holder_id, is_proxy=is_proxy, **kw)
    db.add(e)
    await db.flush()
    if is_proxy:
        await notify(db, line.holder_id, f"{op.name} 代您登记了「{etype_name(etype)}」：{line.code}", "line", line.id)
    return e


def etype_name(t: str) -> str:
    return {
        "SIGN": "签收", "CONSUME": "耗用", "SPLIT_OUT": "拆出", "SPLIT_IN": "拆入", "HOLD": "暂存",
        "MOVE": "更新位置", "TRANSFER_REQ": "发起转交", "TRANSFER_OK": "转交确认", "TRANSFER_REJ": "转交拒绝",
        "RETURN": "良品退库", "SCRAP": "报废退库", "REVERSAL": "冲销", "QCONFIRM": "季度在用确认",
        "RENEW": "续期申请", "DUE_CHANGE": "改归还日申请", "CONCLUSION": "回填实验结论",
        "UNLOCK": "管理员解锁",
    }.get(t, t)


# D02 送实验室后多少天内必须回填结论（超期派预警待办）
LAB_CONCLUSION_DAYS = 30


async def _operator(db: AsyncSession, line: LedgerLine, op: User) -> bool:
    holder = await db.get(User, line.holder_id)
    return proxy_check(db, op, holder)


def _check_qty(qty, balance: Decimal) -> Decimal:
    q = D(qty)
    if q <= 0:
        raise BizError("数量必须大于 0")
    if q > balance:
        raise BizError(f"数量超过当前结存 {balance}")
    return q


# ------------------------------------------------------------------ 签收
def sign_mismatch(line: LedgerLine, erp: ErpLine) -> str | None:
    """仅比较签收前的整行。仓储多码签收会把一行拆成多条已签行。"""
    if line.signed:
        return None
    if erp.material_id != line.material_id:
        reason = "物料与配单时不一致"
    elif D(erp.qty) <= 0 or D(erp.qty) != D(line.qty):
        reason = f"数量异常（配单 {qs(line.qty)}，当前 {qs(erp.qty)}）"
    else:
        return None
    return f"金蝶出库单第 {erp.line_no} 行{reason}，暂不能签收，请联系领料对账员核对"


async def _sign_precheck(db: AsyncSession, line: LedgerLine, op: User) -> tuple[ErpLine, ErpDoc]:
    await _guard(db, line, need_signed=False)
    if line.signed:
        raise BizError(f"{line.code} 已签收")
    if op.id != line.holder_id and not is_admin(op):
        raise forbid("签收必须由使用人本人操作，不允许代录")
    # 用锁定读获取最新的单头与分录，避免复用旧快照或在校验后被同步任务改量。
    query = (
        select(ErpLine, ErpDoc).join(ErpLine.doc).options(noload(ErpDoc.lines))
        .where(ErpLine.id == line.erp_line_id)
        .with_for_update(read=True).execution_options(populate_existing=True)
    )
    bound = (await db.execute(query)).one_or_none()
    if bound is None:
        raise BizError("找不到绑定的金蝶出库行，暂不能签收，请联系领料对账员核对")
    erp, doc = bound
    if not doc.erp_approved:
        raise BizError("金蝶单据尚未审核或已作废，审核生效后才能签收")
    mismatch = sign_mismatch(line, erp)
    if mismatch:
        raise BizError(mismatch)
    return erp, doc


async def sign(db: AsyncSession, line: LedgerLine, op: User, photos: list[int], codes: list[str] | None = None,
               checked: list | None = None, batch: str | None = None, note: str | None = None) -> list[LedgerLine]:
    """本人签收。已接仓储时必须扫实物上的仓储条码：一个码挂一条领用行，扫了几个码就分成几条行，
    各码数量合计须等于本行数量。返回签收后的全部行（第一条是原行）。
    checked：整单签收时已核对好的条码（不再重复查仓储）；batch：整单签收的单据号（记在签收事件上）。"""
    erp, doc = await _sign_precheck(db, line, op)
    _require_photos(photos, "签收")
    if not wms.enabled():
        scanned = None
    elif checked is not None:
        scanned = checked
    else:
        scanned = await check_sign_codes(db, line, codes or [], erp, erp_doc=doc)
    now = clock.now()
    lines = [line]
    if scanned:
        first, rest = scanned[0], scanned[1:]
        for bc in rest:
            twin = await _twin(db, line, bc.qty)
            lines.append(twin)
        line.qty = first.qty
        for ln, bc in zip(lines, scanned):
            ln.code = bc.barcode
            db.add(MaterialCode(code=bc.barcode, line_id=ln.id, layer=1, qty_init=bc.qty, source="WMS"))
        await db.flush()
    for ln in lines:
        ln.signed, ln.signed_at = True, now
        extra = {}
        if scanned and ln is line and len(scanned) > 1:
            extra["barcodes"] = [b.barcode for b in scanned]
        if batch:
            extra["batch_doc"] = batch
        await _event(db, ln, "SIGN", op, is_proxy=(op.id != ln.holder_id), qty=ln.qty, photos=photos,
                     note=(note or "").strip() or None, extra=extra or None)
    await close_todos(db, "line", line.id, ("SIGN",))
    return lines


def _check_barcode(db: AsyncSession, line: LedgerLine, bc, erp_doc_no: str | None, mat_code: str) -> None:
    """一个仓储条码能否签到这条行：已出库、物料一致、出库单号一致、数量 > 0。"""
    c = bc.barcode
    if bc.material_code != mat_code:
        raise BizError(f"条码 {c} 是物料 {bc.material_code}，与本行物料 {mat_code} 不符")
    if bc.status != wms.OUTBOUND:
        if bc.status == "IN_STOCK":
            raise BizError(f"仓储系统显示条码 {c} 仍在库，请先在仓储系统做出库")
        raise BizError(f"条码 {c} 在仓储系统中为「{wms.STATUS_NAMES.get(bc.status, bc.status)}」，不能签收")
    if erp_doc_no and bc.out_doc_no and bc.out_doc_no != erp_doc_no:
        raise BizError(f"条码 {c} 出库到 {bc.out_doc_no}，不是本行的单据 {erp_doc_no}")
    if bc.qty <= 0:
        raise BizError(f"条码 {c} 数量为 0")


async def _lookup_codes(db: AsyncSession, codes: list[str]) -> list:
    """去重、查是否已被中台使用、逐个向仓储查询。"""
    codes = [c.strip() for c in codes if c and c.strip()]
    if not codes:
        raise BizError("请扫描实物上的仓储条码后再签收")
    if len(set(codes)) != len(codes):
        raise BizError("同一个条码扫了两次")
    out = []
    for c in codes:
        if await db.scalar(select(MaterialCode.id).where(MaterialCode.code == c)):
            raise BizError(f"条码 {c} 已被其他领用行使用")
        bc = await wms.lookup(c)
        if bc is None:
            raise BizError(f"仓储系统查不到条码 {c}")
        out.append(bc)
    return out


def _check_total(line: LedgerLine, scanned: list) -> None:
    total = sum((b.qty for b in scanned), D(0))
    if total != D(line.qty):
        raise BizError(f"{line.code}：扫到的条码数量合计 {total}，与本行数量 {D(line.qty)} 不一致；"
                       f"一批一码只领了一部分的，请仓库先在仓储系统按实发数量拆码")


async def check_sign_codes(db: AsyncSession, line: LedgerLine, codes: list[str], erp: ErpLine | None,
                           erp_doc: ErpDoc | None = None) -> list:
    """逐个向仓储核对扫到的条码；任何一个不对，整笔签收不生效。"""
    mat = await db.get(Material, line.material_id)
    if erp_doc is None and erp is not None:
        erp_doc = await db.get(ErpDoc, erp.doc_id)
    doc_no = erp_doc.no if erp_doc is not None else None
    out = await _lookup_codes(db, codes)
    for bc in out:
        _check_barcode(db, line, bc, doc_no, mat.code)
    _check_total(line, out)
    return out


async def batch_sign(db: AsyncSession, line_ids: list[int], op: User, photos: list[int], codes: list[str] | None = None,
                     note: str | None = None) -> list[LedgerLine]:
    """整单批量签收：一人领整单时，一次确认这张单据上本人名下的多条待签收行（同一套校验，整笔成功或整笔不生效）。
    已接仓储时一次扫完整单的仓储条码，系统按物料（有出库行号时按行号）把码分到各行，每行合计须等于本行数量。"""
    ids = list(dict.fromkeys(int(i) for i in line_ids or []))
    if not ids:
        raise BizError("请选择要签收的行")
    lines = [await db.get(LedgerLine, i) for i in ids]
    if any(l is None for l in lines):
        raise BizError("领用行不存在")
    erps: dict[int, ErpLine] = {}
    erp_docs: dict[int, ErpDoc] = {}
    for l in lines:
        erps[l.id], erp_docs[l.id] = await _sign_precheck(db, l, op)
    docs = {d.no for d in erp_docs.values() if d is not None}
    if len(docs) != 1 or any(e is None for e in erps.values()):
        raise BizError("整单签收只能签同一张已审核 ERP 单据上的行")
    doc_no = docs.pop()
    _require_photos(photos, "签收")
    assigned: dict[int, list] = {l.id: [] for l in lines}
    if wms.enabled():
        mats = {l.id: (await db.get(Material, l.material_id)).code for l in lines}
        for bc in await _lookup_codes(db, codes or []):
            cands = [l for l in lines if mats[l.id] == bc.material_code]
            if bc.out_line_no is not None:
                cands = [l for l in cands if erps[l.id].line_no == bc.out_line_no]
            if not cands:
                raise BizError(f"条码 {bc.barcode}（物料 {bc.material_code}）不属于本次要签收的行")
            if len(cands) > 1:
                nos = "、".join(str(erps[l.id].line_no) for l in cands)
                raise BizError(f"条码 {bc.barcode} 同时对应本单第 {nos} 行（同一物料），系统分不清，请这几行逐行签收")
            _check_barcode(db, cands[0], bc, erp_docs[cands[0].id].no, mats[cands[0].id])
            assigned[cands[0].id].append(bc)
        for l in lines:
            if not assigned[l.id]:
                raise BizError(f"第 {erps[l.id].line_no} 行（{mats[l.id]}）还没扫仓储条码")
            _check_total(l, assigned[l.id])
    out = []
    for l in lines:
        out += await sign(db, l, op, photos, checked=assigned[l.id] if wms.enabled() else None, batch=doc_no, note=note)
    return out


async def _twin(db: AsyncSession, line: LedgerLine, qty) -> LedgerLine:
    """同一张单据行的另一个条码：复制一条同级领用行（同申请、同单据行、同项目）。"""
    twin = LedgerLine(
        code=await new_line_no(db), level=1, requisition_id=line.requisition_id, req_item_id=line.req_item_id,
        erp_line_id=line.erp_line_id, project_id=line.project_id, material_id=line.material_id, qty=D(qty),
        unit_price=line.unit_price, user_id=line.user_id, holder_id=line.holder_id, location_id=line.location_id,
        due_date=line.due_date, long_cycle=line.long_cycle, long_cycle_max=line.long_cycle_max,
        issued_by=line.issued_by, self_issue=line.self_issue,
    )
    db.add(twin)
    await db.flush()
    twin.root_id = twin.id
    return twin


# ------------------------------------------------------------------ 使用 / 损耗
async def consume(db: AsyncSession, line: LedgerLine, op: User, qty, dest: str | None, is_loss: bool,
                  loss_reason: str | None, note: str | None, photos: list[int], ship_no: str | None = None,
                  location_id: int | None = None) -> Event:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    c = await ledger.load_one(db, line, lock=True)
    q = _check_qty(qty, c.balance)
    extra, loc_id = None, None
    if is_loss:
        if loss_reason not in await dict_codes(db, "LOSS_REASON"):
            raise BizError("请选择损耗原因")
        if loss_reason == "L5" and not (note or "").strip():
            raise BizError("损耗原因为「其他」时必须写说明")
    elif dest not in USE_DESTS:
        raise BizError("使用登记的去向只能选 D01 项目成品 / D02 可靠性实验 / D03 产线试用 / D10 外部送样；"
                       "委外加工、展会 / 出差不扣结存，请用「暂存 / 外出」登记")
    elif dest == "D10":
        # 外部送样：料不再收回，必须写清楚送给了谁
        if not (note or "").strip():
            raise BizError("去向为 D10 外部送样时必须在说明里写收样方（客户 / 单位、联系人）")
    elif dest == "D01":
        # 蓝图 4.1：做成样品或成品交付出货，须关联项目与出货单
        if not (ship_no or "").strip():
            raise BizError("去向为 D01 项目成品时必须填写出货单号")
        extra = {"ship_no": ship_no.strip()}
    elif dest == "D03":
        # 蓝图 4.1：在产线试跑，须填产线工位位置码
        loc_id = (await _location(db, location_id, ("STATION",))).id if location_id else None
        if not loc_id:
            raise BizError("去向为 D03 产线试用时必须选择产线工位")
    _require_photos(photos, "耗用")
    # 损耗不走去向字典：去向一律不记（前端本来不传；接口直接调用传了也忽略，免得字典复盘出现非字典值）
    return await _event(db, line, "CONSUME", op, proxy, qty=q, dest=None if is_loss else dest,
                        is_loss=is_loss, loss_reason=loss_reason if is_loss else None, note=note, photos=photos,
                        location_id=loc_id, extra=extra)


def pending_lab_ids(events: list[Event]) -> list[int]:
    """从同一份事件快照推导待填实验，供台账展示和批量去向复核共用。"""
    concluded = {(e.extra or {}).get("for") for e in events if e.etype == "CONCLUSION"}
    return [
        e.id for e in ledger.effective(events)
        if e.etype == "CONSUME" and e.dest == "D02" and not e.is_loss and e.id not in concluded
    ]


async def lab_pending(db: AsyncSession, line_ids: list[int] | None = None) -> list[Event]:
    """D02 可靠性实验耗用里还没回填结论的事件。"""
    q = select(Event).where(Event.etype == "CONSUME", Event.dest == "D02", Event.is_loss.is_(False),
                            Event.status == "EFFECTIVE")
    if line_ids is not None:
        q = q.where(Event.line_id.in_(line_ids or [0]))
    events = list((await db.scalars(q)).all())
    if not events:
        return []
    done = {(e.extra or {}).get("for") for e in (await db.scalars(
        select(Event).where(Event.etype == "CONCLUSION", Event.line_id.in_({e.line_id for e in events})))).all()}
    reversed_ids = set((await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL",
                                                                         Event.status == "EFFECTIVE"))).all())
    return [e for e in events if e.id not in done and e.id not in reversed_ids]


async def conclusion(db: AsyncSession, target: Event, op: User, text: str, photos: list[int] | None) -> Event:
    """D02 回填实验结论：追加一条结论事件，不改原耗用事件。"""
    if target.etype != "CONSUME" or target.dest != "D02" or target.is_loss or target.status != "EFFECTIVE":
        raise BizError("只有 D02 可靠性实验的耗用需要回填结论")
    line = await db.get(LedgerLine, target.line_id)
    if line.voided:
        raise BizError("该行已作废")
    proxy = await _operator(db, line, op)
    if target not in await lab_pending(db, [line.id]):
        raise BizError("该实验已回填结论")
    if not (text or "").strip():
        raise BizError("请填写实验结论")
    e = await _event(db, line, "CONCLUSION", op, proxy, note=text.strip(), photos=photos or None,
                     extra={"for": target.id})
    if not await lab_pending(db, [line.id]):
        await close_todos(db, "line", line.id, ("LAB_CONCLUSION",))
    return e


# ------------------------------------------------------------------ 拆分换码
async def split(db: AsyncSession, line: LedgerLine, op: User, pieces: list, loss_qty, loss_reason: str | None,
                note: str | None, photos: list[int]) -> dict:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    code_rec = await db.scalar(select(MaterialCode).where(MaterialCode.code == line.code))
    if code_rec and code_rec.layer >= 3:
        raise BizError("物料码已到第三层，不能再拆分；请退库后重新赋码")
    c = await ledger.load_one(db, line, lock=True)
    ps = [D(p) for p in pieces]
    if not ps or any(p <= 0 for p in ps):
        raise BizError("至少拆出一份，且每份数量大于 0")
    loss = D(loss_qty)
    if loss < 0:
        raise BizError("损耗不能为负")
    remainder = c.balance - sum(ps) - loss
    if remainder < 0:
        raise BizError(f"拆出合计 + 损耗 超过当前结存 {c.balance}")
    if loss > 0 and loss_reason not in await dict_codes(db, "LOSS_REASON"):
        raise BizError("有损耗时必须选择损耗原因")
    _require_photos(photos, "拆分")
    layer = (code_rec.layer if code_rec else 1) + 1
    source = "WMS" if (code_rec is not None and code_rec.source == "WMS") else "RM"
    if source == "WMS":
        # 原码是仓储条码：新码（含余量）向仓储申请；仓储出错则整笔不生效
        if not wms.enabled():
            raise BizError("该物料码由仓储系统发放，但仓储接口未配置，暂不能拆分")
        want = ps + ([remainder] if remainder > 0 else [])
        mat = await db.get(Material, line.material_id)
        proj = await db.get(Project, line.project_id)
        got = await wms.request_split(line.code, mat.code, want, op.name, proj.code)
        for g in got:
            if await db.scalar(select(MaterialCode.id).where(MaterialCode.code == g)):
                raise BizError(f"仓储系统发的新码 {g} 已被使用，请联系管理员")
        new_codes = iter(got)
    else:
        new_codes = None

    async def next_code() -> str:
        return next(new_codes) if new_codes is not None else await new_code(db)

    if loss > 0:
        await _event(db, line, "CONSUME", op, proxy, qty=loss, is_loss=True, loss_reason=loss_reason,
                     note=note or "拆分时损耗", photos=photos)
    out = await _event(db, line, "SPLIT_OUT", op, proxy, qty=sum(ps), note=note, photos=photos,
                       extra={"pieces": [str(p) for p in ps], "remainder": str(remainder)})
    now = clock.now()
    parent_id = line.id if line.level == 1 else line.parent_id
    children = []
    for p in ps:
        child = LedgerLine(
            code=await next_code(), root_id=line.root_id, parent_id=parent_id, level=2,
            requisition_id=line.requisition_id, req_item_id=line.req_item_id, project_id=line.project_id,
            material_id=line.material_id, qty=p, unit_price=line.unit_price, user_id=line.user_id,
            holder_id=line.holder_id, location_id=line.location_id, due_date=line.due_date,
            long_cycle=line.long_cycle, long_cycle_max=line.long_cycle_max, signed=True, signed_at=now,
            issued_by=line.issued_by, split_event_id=out.id,
        )
        db.add(child)
        await db.flush()
        db.add(MaterialCode(code=child.code, line_id=child.id, parent_code=line.code, layer=layer, qty_init=p,
                            source=source))
        db.add(Event(line_id=child.id, code=child.code, etype="SPLIT_IN", qty=p, operator_id=op.id,
                     holder_id=child.holder_id, is_proxy=proxy, photos=photos, extra={"from": line.code}))
        children.append(child)
    # 原码提交即失效：余量换新码
    if code_rec:
        code_rec.replaced, code_rec.replaced_at = True, now
    old_code = line.code
    if remainder > 0:
        line.code = await next_code()
        db.add(MaterialCode(code=line.code, line_id=line.id, parent_code=old_code, layer=layer, qty_init=remainder,
                            source=source))
    out.extra = {**(out.extra or {}), "children": [ch.code for ch in children], "new_code": line.code if remainder > 0 else None}
    await db.flush()
    return {"children": [ch.code for ch in children], "remainder": str(remainder),
            "remainder_code": line.code if remainder > 0 else None}


# ------------------------------------------------------------------ 暂存 / 更新位置
async def _location(db: AsyncSession, location_id: int, kinds: tuple[str, ...] = ("STOCK", "STATION")) -> Location:
    loc = await db.get(Location, location_id) if location_id else None
    if not loc or not loc.active or loc.kind not in kinds:
        raise BizError("请选择有效的库位")
    return loc


def _place_text(text: str | None) -> str:
    t = (text or "").strip()
    if not t:
        raise BizError("请填写临时位置，如：上海光博会 3 号馆 A12 / 东莞某某加工厂")
    if len(t) > 128:
        raise BizError("临时位置最多 128 个字")
    return t


async def out_dest(db: AsyncSession, line: LedgerLine, events: list[Event] | None = None) -> str | None:
    """行当前处于"外出"（委外加工 / 展会·出差）时返回去向编码，否则 None。"""
    if not line.location_text:
        return None
    if events is not None:
        last = next((e for e in reversed(events) if e.etype == "HOLD" and e.status == "EFFECTIVE"), None)
    else:
        last = await db.scalar(select(Event).where(Event.line_id == line.id, Event.etype == "HOLD", Event.status == "EFFECTIVE")
                               .order_by(Event.id.desc()).limit(1))
    return last.dest if last is not None and last.dest in OUT_DESTS else None


async def hold(db: AsyncSession, line: LedgerLine, op: User, location_id: int | None, note: str | None, photos: list[int],
               dest: str = "D04", location_text: str | None = None) -> Event:
    """暂存（D04，选固定库位码）或外出（D08 委外加工 / D09 展会·出差，填临时位置文本）。都不动结存。"""
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    if dest not in HOLD_DESTS:
        raise BizError("暂存 / 外出的去向只能选 D04 WIP 暂存 / D08 委外加工 / D09 展会 / 出差")
    c = await ledger.load_one(db, line, lock=True)
    st = ledger.status_of(line, c)
    if st == "S5":
        raise BizError("超期未结案的行不能暂存或外出，请先退库、报废或申请改归还日")
    if st == "S3" and dest == "D04" and not line.location_text:
        raise BizError("已在暂存中，换位置请用「更新位置」")
    if c.balance <= 0:
        raise BizError("结存为 0，无需暂存")
    _require_photos(photos, "暂存 / 外出")
    if dest == "D04":
        loc = await _location(db, location_id)
        line.location_id, line.location_text = loc.id, None
        return await _event(db, line, "HOLD", op, proxy, location_id=loc.id, dest="D04", note=note, photos=photos)
    place = _place_text(location_text)
    line.location_id, line.location_text = None, place
    return await _event(db, line, "HOLD", op, proxy, dest=dest, note=note, photos=photos, extra={"place": place})


async def move(db: AsyncSession, line: LedgerLine, op: User, location_id: int | None, note: str | None, photos: list[int] | None,
               location_text: str | None = None) -> Event:
    """更新位置：选固定库位码（外出回来也用这个）；外出期间换临时位置可填文本。"""
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    c = await ledger.load_one(db, line, lock=True)
    if ledger.status_of(line, c) != "S3":
        raise BizError("只有暂存 / 外出中的行可以更新位置")
    if location_id:
        loc = await _location(db, location_id)
        line.location_id, line.location_text = loc.id, None
        return await _event(db, line, "MOVE", op, proxy, location_id=loc.id, note=note, photos=photos or None)
    od = await out_dest(db, line, c.events)
    if od is None:
        raise BizError("暂存位置请从库位码中选择；自定义临时位置只用于委外加工、展会 / 出差")
    place = _place_text(location_text)
    line.location_text = place
    return await _event(db, line, "MOVE", op, proxy, dest=od, note=note, photos=photos or None, extra={"place": place})


# ------------------------------------------------------------------ 转交
async def _pending_transfer(db: AsyncSession, line: LedgerLine) -> Event | None:
    return await db.scalar(select(Event).where(Event.line_id == line.id, Event.etype == "TRANSFER_REQ",
                                               Event.status == "PENDING"))


async def transfer_request(db: AsyncSession, line: LedgerLine, op: User, to_user_id: int | None, reason: str,
                           external_name: str | None = None) -> Event:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    if not (reason or "").strip():
        raise BizError("请填写转交原因")
    external = (external_name or "").strip()
    to = None
    if not external:
        to = await db.get(User, to_user_id) if to_user_id else None
        if not to or not to.active:
            raise BizError("受让人不存在或已停用")
        if to.id == line.holder_id:
            raise BizError("受让人不能是当前持有人")
    if (await ledger.load_one(db, line, lock=True)).balance <= 0:
        raise BizError("结存为 0，无需转交")
    if await _pending_transfer(db, line):
        raise BizError("已有待确认的转交，请等待受让人处理")
    if external:
        # 蓝图 3.3：受让人不在通讯录时标"外部 / 待认领"，不得直接改持有人；由领料专员指派账号后再确认
        e = await _event(db, line, "TRANSFER_REQ", op, proxy, reason=reason, dest="D07", status="PENDING",
                         extra={"external": external})
        for k in await users_with_role(db, "KEEPER"):
            await add_todo(db, k.id, "TRANSFER_ASSIGN", f"外部受让待认领：{line.code} → {external}", "event", e.id,
                           due_hours=48)
        return e
    e = await _event(db, line, "TRANSFER_REQ", op, proxy, to_user_id=to.id, reason=reason, dest="D07", status="PENDING")
    await add_todo(db, to.id, "TRANSFER_CONFIRM", f"请确认接收转交：{line.code}", "event", e.id)
    return e


async def transfer_assign(db: AsyncSession, req: Event, op: User, to_user_id: int) -> Event:
    """领料对账员把"外部 · 待认领"的转交指派给系统账号，之后走受让人确认。"""
    require_perm(op, "transfer:assign", msg="外部受让由领料对账员认领指派")
    if req.etype != "TRANSFER_REQ" or req.status != "PENDING" or not (req.extra or {}).get("external"):
        raise BizError("只有待认领的外部转交可以指派")
    line = await db.get(LedgerLine, req.line_id)
    await _guard(db, line)
    to = await db.get(User, to_user_id) if to_user_id else None
    if not to or not to.active:
        raise BizError("受让人不存在或已停用")
    if to.id == line.holder_id:
        raise BizError("受让人不能是当前持有人")
    req.status, req.reviewed_by, req.reviewed_at = "ASSIGNED", op.id, clock.now()
    await close_todos(db, "event", req.id)
    e = Event(line_id=line.id, code=line.code, etype="TRANSFER_REQ", operator_id=req.operator_id,
              holder_id=line.holder_id, is_proxy=req.is_proxy, to_user_id=to.id, reason=req.reason, dest="D07",
              status="PENDING", extra={"external": req.extra["external"], "assigned_from": req.id,
                                       "assigned_by": op.id})
    db.add(e)
    await db.flush()
    await add_todo(db, to.id, "TRANSFER_CONFIRM", f"请确认接收转交：{line.code}", "event", e.id)
    await notify(db, line.holder_id, f"外部转交已指派给 {to.name}，待其确认：{line.code}", "line", line.id)
    return e


async def transfer_cancel(db: AsyncSession, req: Event, op: User) -> Event:
    """发起人（或持有人）撤回待确认的转交。"""
    if req.etype != "TRANSFER_REQ" or req.status != "PENDING":
        raise BizError("该转交已处理")
    line = await db.get(LedgerLine, req.line_id)
    if op.id not in (req.operator_id, line.holder_id) and not is_admin(op):
        raise forbid("只有发起人或持有人可以撤回转交")
    req.status, req.reviewed_by, req.reviewed_at = "CANCELLED", op.id, clock.now()
    await close_todos(db, "event", req.id)
    if req.to_user_id and req.to_user_id != op.id:
        await notify(db, req.to_user_id, f"{op.name} 已撤回转交：{line.code}", "line", line.id)
    return req


async def transfer_decide(db: AsyncSession, req: Event, op: User, accept: bool) -> Event:
    if req.etype != "TRANSFER_REQ" or req.status != "PENDING":
        raise BizError("该转交已处理")
    if op.id != req.to_user_id and not is_admin(op):
        raise forbid("只有受让人本人可以确认")
    if not req.to_user_id:
        raise BizError("该外部转交尚未指派受让人，请先指派后再确认")
    line = await db.get(LedgerLine, req.line_id)
    if accept:
        # 只有"接收"才改持有人、需要校验行状态；拒绝不动台账，锁定 / 作废的行也要能拒绝，免得待办一直挂着
        await _guard(db, line)
        if (await ledger.load_one(db, line, lock=True)).balance <= 0:
            raise BizError("该物料结存已为 0（发起转交后已用完或退库 / 报废），不能接收，请点「拒绝」")
    target_id = req.to_user_id
    proxy = op.id != target_id
    req.status = "EFFECTIVE" if accept else "REJECTED"
    req.reviewed_by, req.reviewed_at = op.id, clock.now()
    await close_todos(db, "event", req.id)
    target = await db.get(User, target_id)
    who = f"{op.name}（代 {target.name}）" if proxy else op.name
    if not accept:
        await notify(db, req.holder_id, f"{who} 拒绝接收转交：{line.code}", "line", line.id)
        if proxy:
            await notify(db, target_id, f"{op.name} 代您拒绝了转交：{line.code}", "line", line.id)
        return req
    old_holder = line.holder_id
    line.holder_id = target_id  # 超期责任与升级对象随新持有人
    e = Event(line_id=line.id, code=line.code, etype="TRANSFER_OK", operator_id=op.id, holder_id=target_id,
              to_user_id=target_id, is_proxy=proxy, reason=req.reason, dest="D07",
              extra={"from": old_holder, "req": req.id})
    db.add(e)
    await db.flush()
    await notify(db, old_holder, f"{who} 已确认接收：{line.code}", "line", line.id)
    if proxy:
        await notify(db, target_id, f"{op.name} 代您确认接收转交：{line.code}", "line", line.id)
    await _reassign_line_requests(db, line)
    return e


async def reassign_user_requests(db: AsyncSession, user: User) -> None:
    """持有人的直属上级变了（账号管理或企微通讯录同步）：名下行待审的续期 / 改归还日改派给新上级。"""
    pending = select(Event.line_id).where(Event.etype.in_(("RENEW", "DUE_CHANGE")), Event.status == "PENDING")
    for line in (await db.scalars(select(LedgerLine).where(LedgerLine.holder_id == user.id, LedgerLine.id.in_(pending)))).all():
        await _reassign_line_requests(db, line, "（直属上级变更后改派）")


async def _reassign_line_requests(db: AsyncSession, line: LedgerLine, why: str = "（转交后改派）") -> None:
    """转交或直属上级变更后，该行待审的续期 / 改归还日改由新持有人的直属上级（及审核人岗）审核：
    原审核待办关闭，重新派发待办。"""
    for r in (await db.scalars(select(Event).where(Event.line_id == line.id, Event.etype.in_(("RENEW", "DUE_CHANGE")),
                                                   Event.status == "PENDING"))).all():
        await close_todos(db, "event", r.id, ("LINE_APPROVE",))
        what = (f"续期审核：{line.code} 续 {r.extra['months']} 个月" if r.etype == "RENEW"
                else f"改归还日审核：{line.code} → {r.extra['new_date']}")
        await _push_line_approval(db, line, r, what + why)


# ------------------------------------------------------------------ 退库 / 报废退库（统一开具退库单 TL）
async def return_(db: AsyncSession, line: LedgerLine, op: User, qty, note: str | None, photos: list[int] | None) -> Event:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    c = await ledger.load_one(db, line, lock=True)
    q = _check_qty(qty, c.balance)
    e = await _event(db, line, "RETURN", op, proxy, qty=q, dest="D06", note=note, photos=photos or None)
    for k in await users_with_role(db, "KEEPER"):
        await add_todo(db, k.id, "RETURN_DOC", f"待核销退库（良品）：{line.code} 退 {q}", "event", e.id, due_hours=48)
    return e


async def scrap(db: AsyncSession, line: LedgerLine, op: User, mode: str, qty, reason: str | None, box: str | None,
                note: str | None, photos: list[int]) -> Event:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    c = await ledger.load_one(db, line, lock=True)
    _require_photos(photos, "报废")
    if mode == "RESIDUE":
        # 路径 A：用完后的残料，按损耗清零；不开退库单
        if c.balance <= 0:
            raise BizError("结存已为 0")
        return await _event(db, line, "CONSUME", op, proxy, qty=c.balance, is_loss=True, loss_reason="L2",
                            scrap_mode="RESIDUE", note=note or "残料直接报废", photos=photos)
    if mode != "WHOLE":
        raise BizError("报废方式只能是残料或整件")
    q = _check_qty(qty, c.balance)
    if reason not in await dict_codes(db, "SCRAP_REASON"):
        raise BizError("请选择报废原因")
    box_loc = None
    if box:
        box_loc = await db.scalar(select(Location).where(Location.code == box, Location.kind == "SCRAP_BOX",
                                                         Location.active.is_(True)))
        if not box_loc:
            raise BizError("所选暂存箱号无效")
    e = await _event(
        db, line, "SCRAP", op, proxy, qty=q, dest="D05", scrap_mode="WHOLE", scrap_reason=reason,
        box=box_loc.code if box_loc else None,
        location_id=box_loc.id if box_loc else None,
        note=note, photos=photos,
    )
    for k in await users_with_role(db, "KEEPER"):
        await add_todo(db, k.id, "RETURN_DOC", f"待核销退库（报废）：{line.code} 退 {q}", "event", e.id, due_hours=48)
    return e


# ------------------------------------------------------------------ 长周期：季度确认、续期；标准类：改归还日
async def quarter_confirm(db: AsyncSession, line: LedgerLine, op: User, note: str | None, photos: list[int] | None) -> Event:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    if not line.long_cycle:
        raise BizError("只有长周期物料需要季度在用确认")
    if (await ledger.load_one(db, line, lock=True)).balance <= 0:
        raise BizError("结存为 0，无需季度在用确认")
    e = await _event(db, line, "QCONFIRM", op, proxy, note=note, photos=photos or None,
                     extra={"quarter": f"{clock.today().year}-Q{(clock.today().month - 1) // 3 + 1}"})
    await close_todos(db, "line", line.id, ("QCONFIRM",))
    line.long_cycle_lapsed = False
    holder = await db.get(User, line.holder_id)
    if holder.manager_id:
        await notify(db, holder.manager_id, f"{holder.name} 已确认长周期物料仍在使用：{line.code}", "line", line.id)
    return e


async def _line_approver(db: AsyncSession, line: LedgerLine) -> User:
    return await default_approver(db, await db.get(User, line.holder_id))


async def _no_pending(db: AsyncSession, line: LedgerLine, etype: str, what: str) -> None:
    if await db.scalar(select(Event.id).where(Event.line_id == line.id, Event.etype == etype, Event.status == "PENDING")
                       .limit(1)):
        raise BizError(f"该行已有待审核的{what}申请，请等上级处理后再提")


async def _push_line_approval(db: AsyncSession, line: LedgerLine, ev: Event, title: str) -> None:
    pushed: set[int] = set()
    approver = await _line_approver(db, line)
    await add_todo(db, approver.id, "LINE_APPROVE", title, "event", ev.id, due_hours=24, dedupe=True)
    pushed.add(approver.id)
    for agent in await active_delegates(db, approver.id):
        if agent not in (ev.operator_id, line.holder_id) and agent not in pushed:
            await add_todo(db, agent, "LINE_APPROVE", title + "【代理】", "event", ev.id, due_hours=24, dedupe=True)
            pushed.add(agent)
    for ap in await users_with_role(db, "APPROVER"):
        if ap.id not in pushed:
            await add_todo(db, ap.id, "LINE_APPROVE", title, "event", ev.id, due_hours=24, dedupe=True)
            pushed.add(ap.id)
    for uid in {ev.operator_id, line.holder_id}:
        if uid and uid not in pushed:
            u = await db.get(User, uid)
            if u and u.active and has_perm(u, "req:approve"):
                await add_todo(db, u.id, "LINE_APPROVE", title, "event", ev.id, due_hours=24, dedupe=True)
                pushed.add(u.id)


async def renew_request(db: AsyncSession, line: LedgerLine, op: User, months: int, reason: str) -> Event:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    if not line.long_cycle:
        raise BizError("只有长周期物料可以续期")
    if not 1 <= int(months) <= 12:
        raise BizError("每次续期 1–12 个月")
    if not (reason or "").strip():
        raise BizError("请填写续期原因")
    await _no_pending(db, line, "RENEW", "续期")
    e = await _event(db, line, "RENEW", op, proxy, reason=reason, status="PENDING", extra={"months": int(months)})
    await _push_line_approval(db, line, e, f"续期审核：{line.code} 续 {months} 个月")
    return e


async def due_change_request(db: AsyncSession, line: LedgerLine, op: User, new_date: date, reason: str) -> Event:
    await _guard(db, line)
    proxy = await _operator(db, line, op)
    if new_date <= clock.today():
        raise BizError("新的归还日必须晚于今天")
    if line.long_cycle and line.long_cycle_max and new_date > line.long_cycle_max:
        raise BizError("超过长周期最长期限，请走续期")
    if not (reason or "").strip():
        raise BizError("请填写原因")
    await _no_pending(db, line, "DUE_CHANGE", "改归还日")
    e = await _event(db, line, "DUE_CHANGE", op, proxy, reason=reason, status="PENDING",
                     extra={"new_date": new_date.isoformat()})
    await _push_line_approval(db, line, e, f"改归还日审核：{line.code} → {new_date}")
    return e


async def line_request_decide(db: AsyncSession, req: Event, op: User, approve: bool, note: str | None) -> Event:
    if req.etype not in ("RENEW", "DUE_CHANGE") or req.status != "PENDING":
        raise BizError("该申请已处理")
    line = await db.get(LedgerLine, req.line_id)
    if not has_perm(op, "req:approve"):
        if op.id == req.operator_id or op.id == line.holder_id:
            raise forbid("不能审核自己的申请")
        approver = await _line_approver(db, line)
        if not (
            op.id == approver.id
            or op.id in await active_delegates(db, approver.id)
        ):
            raise forbid("只有持有人的直属上级（或其代理人）或审核人可以审核")
    if approve and req.etype == "DUE_CHANGE" and date.fromisoformat(req.extra["new_date"]) <= clock.today():
        raise BizError("申请的新归还日已过，不能再批准，请驳回后由持有人重新申请")
    req.status = "EFFECTIVE" if approve else "REJECTED"
    req.reviewed_by, req.reviewed_at = op.id, clock.now()
    req.note = note
    await close_todos(db, "event", req.id)
    if approve:
        if req.etype == "RENEW":
            months = int(req.extra["months"])
            base = max(line.due_date, clock.today())
            line.due_date = add_months(base, months)
            line.long_cycle_max = line.due_date
            line.long_cycle_lapsed = False
        else:
            line.due_date = date.fromisoformat(req.extra["new_date"])
    await notify(db, req.operator_id, f"{etype_name(req.etype)}已{'通过' if approve else '驳回'}：{line.code}", "line", line.id)
    return req


# ------------------------------------------------------------------ 冲销（中台侧差错）
def can_review_reversal(rev: Event, op: User) -> bool:
    return (rev.etype == "REVERSAL" and rev.status == "PENDING"
            and rev.operator_id != op.id and has_perm(op, "recon:close"))


async def _reversal_reviewer_ids(db: AsyncSession) -> set[int]:
    """按关账复核权限查找启用账号，同一人兼任多个岗位只分派一次。"""
    ids = set()
    for role in roles_with_perm("recon:close"):
        ids.update(u.id for u in await users_with_role(db, role))
    return ids


async def _assign_reversal_reviews(db: AsyncSession, rev: Event, reviewer_ids: set[int]) -> None:
    for uid in sorted(reviewer_ids - {rev.operator_id}):
        await add_todo(db, uid, "REVERSAL_REVIEW", f"冲销复核：{rev.code} 事件 #{rev.reverses_id}",
                       "event", rev.id, due_at=rev.created_at + timedelta(hours=24))


async def sync_reversal_reviews(db: AsyncSession) -> None:
    """补派升级前的待复核冲销。保留已有的有效待办和原截止时间，不改变冲销状态。"""
    pending = (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == "PENDING"))).all()
    if not pending:
        return
    reviewers = await _reversal_reviewer_ids(db)
    assigned: dict[int, set[int]] = {rev.id: set() for rev in pending}
    operators = {rev.id: rev.operator_id for rev in pending}
    tasks = await db.scalars(select(Todo).where(
        Todo.kind == "REVERSAL_REVIEW", Todo.ref_type == "event", Todo.ref_id.in_(operators),
        Todo.level == 1, Todo.state == "OPEN",
    ))
    for task in tasks:
        if task.user_id == operators[task.ref_id] or task.user_id not in reviewers:
            await close_todo(db, task)
        else:
            assigned[task.ref_id].add(task.user_id)
    for rev in pending:
        await _assign_reversal_reviews(db, rev, reviewers - assigned[rev.id])


async def reversal_request(db: AsyncSession, target: Event, op: User, reason: str) -> Event:
    require_perm(op, "reversal:request", "recon:close", msg="发起冲销需要冲销发起或关账复核权限")
    if target.etype not in ("CONSUME", "RETURN", "SCRAP", "SPLIT_OUT") or target.status != "EFFECTIVE":
        raise BizError("只能冲销有效的耗用 / 退库 / 报废 / 拆分事件")
    if await db.scalar(select(Event.id).where(Event.reverses_id == target.id, Event.status.in_(("PENDING", "EFFECTIVE")))):
        raise BizError("该事件已有冲销")
    if not (reason or "").strip():
        raise BizError("请填写冲销原因")
    if await period_closed(db, target.created_at):
        raise BizError("该事件所在月份已关账，不能冲销")
    line = await db.get(LedgerLine, target.line_id)
    e = Event(line_id=line.id, code=line.code, etype="REVERSAL", qty=target.qty, operator_id=op.id,
              holder_id=line.holder_id, reverses_id=target.id, reason=reason, status="PENDING")
    db.add(e)
    await db.flush()
    await _assign_reversal_reviews(db, e, await _reversal_reviewer_ids(db))
    return e


async def reversal_decide(db: AsyncSession, rev: Event, op: User, approve: bool, note: str | None) -> Event:
    require_perm(op, "recon:close", msg="复核冲销需要关账复核权限")
    await db.refresh(rev, with_for_update=True)  # 多人同时处理同一待办时，只允许首个决定生效
    if rev.etype != "REVERSAL" or rev.status != "PENDING":
        raise BizError("该冲销已处理")
    if rev.operator_id == op.id:
        raise forbid("发起人和复核人不能是同一人")
    target = await db.get(Event, rev.reverses_id)
    line = await db.get(LedgerLine, rev.line_id)
    await db.refresh(line, with_for_update=True)  # 与该行上的其他动作串行，结存按最新事件算
    if approve and await period_closed(db, target.created_at):
        # 发起时还没关账、复核前已完成关账：同样不能再改该月的数，只能驳回
        raise BizError(f"该事件所在月份 {target.created_at:%Y-%m} 已关账，冲销不能生效，请驳回；如需更正请在本月补登")
    if approve and target.etype == "SPLIT_OUT":
        kids = list((await db.scalars(select(LedgerLine).where(LedgerLine.split_event_id == target.id))).all())
        for k in kids:
            # 只看生效或待审的事件：已撤回 / 已拒绝的转交、被驳回的申请不算"发生过业务"
            used = await db.scalar(select(Event.id).where(Event.line_id == k.id, Event.etype != "SPLIT_IN",
                                                          Event.status.in_(("EFFECTIVE", "PENDING"))).limit(1))
            if used:
                raise BizError(f"子行 {k.code} 已发生业务，不能冲销该拆分")
        for k in kids:
            k.voided = True
            code = await db.scalar(select(MaterialCode).where(MaterialCode.code == k.code))
            if code:
                code.replaced, code.replaced_at = True, clock.now()
    rev.status = "EFFECTIVE" if approve else "REJECTED"
    rev.reviewed_by, rev.reviewed_at, rev.note = op.id, clock.now(), note
    await close_todos(db, "event", rev.id)
    if approve and target.etype in ("RETURN", "SCRAP"):
        await close_todos(db, "event", target.id, ("RETURN_DOC",))  # 退库/报废退库已冲销，关闭待核销待办
    if approve:
        c = await ledger.load_one(db, line, lock=True)
        if c.balance < 0 or c.balance > D(line.qty):
            line.locked, line.lock_reason = True, "冲销后结存异常"
        elif line.locked:
            # 蓝图 3.6：冲销修正后结存恢复正常即解锁，原因留在冲销事件里
            line.locked, line.lock_reason = False, None
            await close_todos(db, "line", line.id, ("LOCKED_LINE",))
            await notify(db, line.holder_id, f"{line.code} 已通过冲销修正结存（{rev.reason}），解除锁定", "line", line.id)
    await notify(db, rev.operator_id, f"冲销已{'通过' if approve else '驳回'}：{line.code}", "line", line.id)
    return rev


async def unlock_line(db: AsyncSession, line: LedgerLine, op: User, reason: str) -> Event:
    """系统管理员解锁结存异常锁定的领用行（须结存已在正常区间 [0, qty]，留痕并关闭 LOCKED_LINE 待办）。"""
    if not is_admin(op):
        raise forbid("仅系统管理员可解锁异常领用行")
    await db.refresh(line, with_for_update=True)
    if line.voided:
        raise BizError("该行已作废")
    if not line.locked:
        raise BizError("该领用行未锁定")
    note = (reason or "").strip()
    if not note:
        raise BizError("请填写解锁原因")
    c = await ledger.load_one(db, line, lock=True)
    if c.balance < 0 or c.balance > D(line.qty):
        raise BizError(f"当前结存仍异常（{c.balance}，领用数量 {D(line.qty)}），请先通过冲销修正事件流水后再解锁")
    prev_reason = line.lock_reason
    line.locked, line.lock_reason = False, None
    await close_todos(db, "line", line.id, ("LOCKED_LINE",))
    ev = await _event(
        db,
        line,
        "UNLOCK",
        op,
        is_proxy=False,
        reason=note,
        extra={"prev_lock_reason": prev_reason} if prev_reason else None,
    )
    if line.holder_id != op.id:
        await notify(db, line.holder_id, f"{op.name} 已解锁领用行 {line.code}（{note}）", "line", line.id)
    return ev


register_manager_changed_hook(reassign_user_requests)

"""对账与关账：单据号 + 行号 + 数量 三字段逐单核对；差额必须为 0 才能关账。"""
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from ....core import clock
from ....core.errors import BizError
from ....db.models import DocAlloc, ErpDoc, ErpLine, Event, LedgerLine, ReconDiff, User
from ....platform.common import D, add_todo, close_todos, dict_codes, period_of, users_with_role
from ....platform.policies import admin_bypasses_sod, has_perm, require_perm
from ....platform.queries import doc_source_scopes, period_closed, resolve_erp_line_sources, set_period_close

KIND_NAMES = {
    "LL_UNBOUND": "ERP 有单、中台无明细",
    "LL_MISMATCH": "领料数量不一致",
    "TL_MISMATCH": "退料分摊不平",
    "BF_MISMATCH": "报废分摊不平",
    "EVT_NO_ERP": "中台已退/报废、ERP 无单",
    "ERP_UNPOSTED": "ERP 单据已反审核 / 作废",
}


async def _lines_by_doc(db: AsyncSession, doc_ids: list[int]) -> dict[int, list[ErpLine]]:
    if not doc_ids:
        return {}
    out: dict[int, list[ErpLine]] = defaultdict(list)
    for ln in (await db.scalars(select(ErpLine).where(ErpLine.doc_id.in_(doc_ids)).order_by(ErpLine.line_no, ErpLine.id))).all():
        out[ln.doc_id].append(ln)
    return out


async def _adjustments(db: AsyncSession) -> dict[tuple[str, int], Decimal]:
    adj: dict[tuple[str, int], Decimal] = defaultdict(lambda: D(0))
    docs = list((await db.scalars(select(ErpDoc).where(ErpDoc.doc_type == "TZ", ErpDoc.finance_approved.is_(True)))).all())
    lines_map = await _lines_by_doc(db, [d.id for d in docs])
    for doc in docs:
        for ln in lines_map.get(doc.id, []):
            adj[(doc.ref_doc_no, ln.ref_line_no or ln.line_no)] += D(ln.qty)
    return adj


async def _compute(db: AsyncSession) -> tuple[dict[str, dict], set[str]]:
    now = clock.now()
    cur_period = period_of(now)
    adj = await _adjustments(db)
    rows: dict[str, dict] = {}
    history_skip_keys: set[str] = set()
    # 被有效冲销的事件，其分摊不再算作中台明细：ERP 单据上的数量没有了中台对应，差额要进差异池
    reversed_ids = set((await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL", Event.status == "EFFECTIVE"))).all())
    live = DocAlloc.event_id.not_in(reversed_ids) if reversed_ids else true()
    alloc_by_line = dict((await db.execute(select(DocAlloc.erp_line_id, func.sum(DocAlloc.qty)).where(live)
                                           .group_by(DocAlloc.erp_line_id))).all())
    alloc_by_event = dict((await db.execute(select(DocAlloc.event_id, func.sum(DocAlloc.qty)).group_by(DocAlloc.event_id))).all())
    # 未审核 / 已作废的单据也要检查：若金蝶反审核 / 作废了一张中台已经用过的单（领料行已签收、退料报废已分摊），
    # 在金蝶这边数量就算 0，差额进差异池；重新审核后自动平。没用过的未审核 / 已作废单据差额为 0，不进入对账差异
    docs = list((await db.scalars(select(ErpDoc).where(ErpDoc.doc_type != "TZ"))).all())
    lines_map = await _lines_by_doc(db, [d.id for d in docs])
    dispose_lines = [ln for d in docs if d.doc_type in ("TL", "BF") for ln in lines_map.get(d.id, [])]
    line_sources = await resolve_erp_line_sources(db, dispose_lines) if dispose_lines else {}
    for doc in docs:
        approved = doc.erp_approved
        for ln in lines_map.get(doc.id, []):
            erp_qty = (D(ln.qty) + adj.get((doc.no, ln.line_no), D(0))) if approved else D(0)
            base = {"period": period_of(doc.doc_date), "erp_doc_no": doc.no, "erp_line_no": ln.line_no,
                    "material_id": ln.material_id, "erp_qty": erp_qty}
            if doc.doc_type in ("LL", "AB"):
                # 一张单据行可能出了多个仓储条码 → 多条领用行，合计后再比
                bound = list((await db.scalars(select(LedgerLine).where(LedgerLine.erp_line_id == ln.id,
                                                                        LedgerLine.level == 1).order_by(LedgerLine.id))).all())
                if doc.source == "API_REF" and not bound:
                    # 超出同步起始日期、按退废单源单号自动补拉的历史源领料单（未绑定新台账领用行）：
                    # 仅作双向追溯与历史核对镜像，不产生旧月份 LL_UNBOUND 差异阻断关账；一旦绑定或晋升为 API 则自动纳入。
                    history_skip_keys.add(f"ERP:{ln.id}")
                    continue
                if not approved:
                    bound = [x for x in bound if x.signed]  # 未审核/已作废时只有已签收的行才说明单据曾经生效
                line = bound[0] if bound else None
                detail = sum((D(x.qty) for x in bound), D(0))
                kind = ("ERP_UNPOSTED" if not approved else "LL_MISMATCH" if line else "LL_UNBOUND")
                rows[f"ERP:{ln.id}"] = {**base, "kind": kind, "detail_qty": detail, "line_id": line.id if line else None,
                                       "owner_hint": line.issued_by if line else None}
            else:
                detail = D(alloc_by_line.get(ln.id, 0))
                sinfo = line_sources.get(ln.id)
                # 动态历史源单规则：退废明细有明确源领料单号但该源单不在本地在管 erp_doc 中且无分摊时，
                # 属于历史基线领料的后续退废，保留镜像追溯展示但不产生虚假新台账对账差异；
                # 一旦后续源单补齐进本地 erp_doc 或发生分摊，下次对账自动动态纳入。
                if sinfo and sinfo["src_scope"] == "HISTORY" and detail == 0:
                    history_skip_keys.add(f"ERP:{ln.id}")
                    continue
                ledgers = (sinfo or {}).get("ledger_lines") or []
                ll0 = ledgers[0] if ledgers else None
                kind = ("ERP_UNPOSTED" if not approved else "TL_MISMATCH" if doc.doc_type == "TL"
                        else "BF_MISMATCH")
                rows[f"ERP:{ln.id}"] = {**base, "kind": kind, "detail_qty": detail,
                                       "line_id": ll0["id"] if ll0 else None,
                                       "owner_hint": ll0["issued_by"] if ll0 else None}
    # 中台有、ERP 无：退库与整件报废事件在 7 天或跨月后仍未挂单
    for e in (await db.scalars(select(Event).where(Event.etype.in_(("RETURN", "SCRAP")), Event.status == "EFFECTIVE"))).all():
        if e.id in reversed_ids or (e.etype == "SCRAP" and e.scrap_mode != "WHOLE"):
            continue
        rest = D(e.qty) - D(alloc_by_event.get(e.id, 0))
        aged = e.created_at < now - timedelta(days=7) or period_of(e.created_at) < cur_period
        key = f"EVT:{e.id}"
        if aged or key in rows:
            line = await db.get(LedgerLine, e.line_id)
            rows[key] = {"period": period_of(e.created_at), "kind": "EVT_NO_ERP", "erp_doc_no": None, "erp_line_no": None,
                         "material_id": line.material_id, "erp_qty": D(0), "detail_qty": rest, "line_id": line.id,
                         "event_id": e.id, "owner_hint": line.issued_by}
    return rows, history_skip_keys


async def run(db: AsyncSession) -> dict:
    rows, history_skip_keys = await _compute(db)
    existing = {d.key: d for d in (await db.scalars(select(ReconDiff))).all()}
    # 按岗派单：优先派给「对账专员」岗任务池，若未配置则兜底「领料专员」岗（绝不写死单个具体人）
    recon_pool = await users_with_role(db, "RECON") or await users_with_role(db, "KEEPER")
    opened = 0
    for key, r in rows.items():
        diff = D(r["erp_qty"]) - D(r["detail_qty"])
        d = existing.get(key)
        if d is None:
            if diff == 0:
                continue
            hint_id = r.get("owner_hint")
            hint_user = await db.get(User, hint_id) if hint_id else None
            owner = hint_user.id if (hint_user and hint_user.active and has_perm(hint_user, "recon:claim")) else None
            d = ReconDiff(key=key, period=r["period"], kind=r["kind"], erp_doc_no=r["erp_doc_no"],
                          erp_line_no=r["erp_line_no"], line_id=r.get("line_id"), event_id=r.get("event_id"),
                          material_id=r["material_id"], owner_id=owner)
            db.add(d)
            await db.flush()
            targets = {u.id for u in recon_pool}
            if owner:
                targets.add(owner)
            for uid in sorted(targets):
                await add_todo(db, uid, "RECON_CLAIM", f"对账差异待认领：{KIND_NAMES[r['kind']]} {r['erp_doc_no'] or key}",
                               "diff", d.id, due_hours=48, dedupe=True)
            opened += 1
        d.kind, d.erp_qty, d.detail_qty, d.diff = r["kind"], r["erp_qty"], r["detail_qty"], diff
        d.line_id = r.get("line_id")
        if diff == 0 and d.state != "RESOLVED":
            d.state, d.resolved_at = "RESOLVED", clock.now()
            if not d.reason_code:
                d.note = d.note or "系统自动平账（单据已补齐）"
            await close_todos(db, "diff", d.id)
        elif diff != 0 and d.state == "RESOLVED":
            d.state, d.resolved_at = ("CLAIMED" if d.claimed_at else "OPEN"), None
    # 差异的来源已不存在：退库 / 报废事件已被冲销，或退废单行动态识别为历史源单（不纳入新台账差异）。
    # 这类差异不会再被算出来，必须在这里平掉，否则差额永远不为 0、月份永远关不了账。
    # 普通 ERP 单据行（ERP: 开头且不在 history_skip_keys）消失只可能是金蝶反审核，保持原样由人工核对。
    for key, d in existing.items():
        if key in rows or d.state == "RESOLVED":
            continue
        if key.startswith("EVT:"):
            d.detail_qty, d.diff = d.erp_qty, D(0)
            d.state, d.resolved_at = "RESOLVED", clock.now()
            if not d.reason_code:
                d.note = d.note or "系统自动平账（事件已冲销）"
            await close_todos(db, "diff", d.id)
        elif key in history_skip_keys:
            d.erp_qty, d.detail_qty, d.diff = D(0), D(0), D(0)
            d.state, d.resolved_at = "RESOLVED", clock.now()
            if not d.reason_code:
                d.note = d.note or "系统自动平账（源单属于历史基线）"
            await close_todos(db, "diff", d.id)
    await db.flush()
    return {"checked": len(rows), "opened": opened}


async def claim(db: AsyncSession, op: User, d: ReconDiff) -> ReconDiff:
    require_perm(op, "recon:claim")
    if d.state == "RESOLVED":
        raise BizError("该差异已平")
    d.owner_id, d.claimed_at, d.state = op.id, clock.now(), "CLAIMED"
    await close_todos(db, "diff", d.id, ("RECON_CLAIM",))
    # 蓝图表 3-7：对账专员认领、处理；关闭差异由关账复核员 + 系统管理员完成（认领人与关闭人不同）
    title = f"对账差异待关闭：{KIND_NAMES.get(d.kind, d.kind)} {d.erp_doc_no or d.key}（认领人 {op.name}）"
    closers = {u.id for role in ("FINANCE", "ADMIN") for u in await users_with_role(db, role)}
    if not admin_bypasses_sod(op):
        closers.discard(op.id)
    for uid in sorted(closers):
        await add_todo(db, uid, "RECON_RESOLVE", title, "diff", d.id, dedupe=True)
    return d


async def resolve(db: AsyncSession, op: User, d: ReconDiff, reason_code: str, method: str, ref: str | None, note: str | None) -> ReconDiff:
    # 蓝图表 3-7 第⑤步：关闭差异由关账复核员 + 系统管理员完成；对账专员只负责第④步认领
    require_perm(op, "recon:resolve")
    if not d.claimed_at:
        raise BizError("该差异还没有对账专员认领，请先认领处理后再关闭")
    if d.owner_id == op.id and not admin_bypasses_sod(op):
        raise BizError("认领人不能关闭自己认领的差异，请由其他关账复核员或系统管理员关闭")
    if reason_code not in await dict_codes(db, "RECON_REASON"):
        raise BizError("请选择差异原因码（不允许「其他」）")
    if method not in ("REVERSAL", "ADJUST", "BIND", "ALLOC"):
        raise BizError("消差方式不正确")
    if method == "ADJUST":
        doc = await db.scalar(select(ErpDoc).where(ErpDoc.no == (ref or "")))
        if not doc or doc.doc_type != "TZ":
            raise BizError("ERP 侧差错须引用调整单号")
        if not doc.finance_approved:
            raise BizError("调整单尚未经关账复核员复核")
    if method == "REVERSAL":
        ev = await db.get(Event, int(ref)) if (ref or "").isdigit() else None
        if not ev or ev.etype != "REVERSAL" or ev.status != "EFFECTIVE":
            raise BizError("中台侧差错须引用已复核生效的冲销事件编号")
    d.reason_code, d.method, d.method_ref, d.note = reason_code, method, ref, note
    await run(db)
    await db.refresh(d)
    if d.diff != 0:
        raise BizError(f"差额仍为 {d.diff}，账未平，不能关闭；请先完成冲销 / 调整单 / 补登 / 分摊")
    return d


async def close_period(db: AsyncSession, op: User, period: str) -> dict:
    require_perm(op, "recon:close")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period or ""):
        raise BizError("关账月份格式应为 YYYY-MM，如 2026-11")
    if period >= period_of(clock.today()):
        raise BizError("只能关已结束的月份")
    # 业务确认（2026-11-25）：该月及之前还有待 IT 复核的冲销，先复核再关账（关账后该冲销只能驳回，误登就改不了了）
    pending = []
    for r in (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == "PENDING"))).all():
        target_ev = await db.get(Event, r.reverses_id)
        if target_ev and period_of(target_ev.created_at) <= period:
            pending.append(r)
    if pending:
        raise BizError(f"{period} 及之前还有 {len(pending)} 笔待复核的冲销，请先由 IT 复核后再关账")
    await run(db)
    open_cnt = await db.scalar(select(func.count()).select_from(ReconDiff).where(ReconDiff.period <= period,
                                                                                 ReconDiff.diff != 0))
    if open_cnt:
        raise BizError(f"{period} 及之前还有 {open_cnt} 条差额不为 0 的差异，账不平不能关账")
    cand_unposted = [
        d for d in (await db.scalars(
            select(ErpDoc).where(ErpDoc.doc_type != "TZ", ErpDoc.posted.is_(False)).order_by(ErpDoc.doc_date, ErpDoc.id)
        )).all()
        if d.erp_approved and period_of(d.doc_date) <= period
    ]
    unposted_scopes = await doc_source_scopes(db, cand_unposted) if cand_unposted else {}
    unposted = [d for d in cand_unposted if not unposted_scopes[d.id]["history_source_only"]]
    if unposted:
        sample = "、".join(d.no for d in unposted[:3])
        more = f" 等 {len(unposted)} 张" if len(unposted) > 3 else ""
        raise BizError(
            f"{period} 及之前还有 {len(unposted)} 张已审核 ERP 单据未确认过账（{sample}{more}），请由对账专员确认过账后再关账"
        )
    pc = await set_period_close(db, period, closed=True, closed_by=op.id, closed_at=clock.now())
    await close_todos(db, "period", int(period.replace("-", "")))
    return pc


async def summary(db: AsyncSession, period: str = "") -> dict:
    """原型「ERP 对账中心」汇总：已平单据 / 差异单据 / 差异率（目标 < 2%），仅统计金蝶已审核且未作废、纳入当期台账对账的单据。"""
    approved_docs = [d for d in (await db.scalars(select(ErpDoc).where(ErpDoc.doc_type != "TZ"))).all()
                     if d.erp_approved and (not period or period_of(d.doc_date) == period)]
    scopes = await doc_source_scopes(db, approved_docs) if approved_docs else {}
    docs = [d for d in approved_docs if not scopes[d.id]["history_source_only"]]
    history_src_docs = len(approved_docs) - len(docs)
    nos = {d.no for d in docs}
    q = select(ReconDiff).where(ReconDiff.diff != 0, ReconDiff.state != "RESOLVED")
    if period:
        q = q.where(ReconDiff.period == period)
    open_diffs = list((await db.scalars(q)).all())
    diff_docs = {d.erp_doc_no for d in open_diffs if d.erp_doc_no in nos}
    no_doc = sum(1 for d in open_diffs if not d.erp_doc_no)
    total = len(nos)
    posted_docs = sum(1 for d in docs if d.posted)
    unposted_docs = total - posted_docs
    pending_tz = int(
        await db.scalar(
            select(func.count()).select_from(ErpDoc).where(ErpDoc.doc_type == "TZ", ErpDoc.finance_approved.is_(False))
        )
        or 0
    )
    pending_revs = list(
        (await db.scalars(select(Event).where(Event.etype == "REVERSAL", Event.status == "PENDING"))).all()
    )
    if period:
        pending_reversals = 0
        for r in pending_revs:
            target_ev = await db.get(Event, r.reverses_id)
            if target_ev and period_of(target_ev.created_at) == period:
                pending_reversals += 1
    else:
        pending_reversals = len(pending_revs)
    return {"period": period or None, "docs": total, "balanced": total - len(diff_docs), "diff_docs": len(diff_docs),
            "posted_docs": posted_docs, "unposted_docs": unposted_docs, "pending_tz": pending_tz,
            "pending_reversals": pending_reversals,
            "history_src_docs": history_src_docs,
            "no_doc_diffs": no_doc, "open_diffs": len(open_diffs),
            "diff_rate": round(len(diff_docs) / total * 100, 1) if total else None, "target": 2}

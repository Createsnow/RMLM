"""看板与报表：验收门槛三项、观察指标、周报挂账、项目视图、损耗、月度与季度清单。"""
import random
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....core import clock
from ....core.config import settings
from ....db.models import (
    DictItem,
    DocAlloc,
    DocRecon,
    ErpDoc,
    ErpLine,
    Event,
    LedgerLine,
    Location,
    Material,
    MaterialCode,
    Project,
    Requisition,
    Todo,
    User,
)
from ....platform.common import D, kv_get, qs, quarter_of
from ....platform.policies import has_perm, visible_user_ids
from ....platform.policies.ops_alerts import TERTIARY, restricted_alert
from ....platform.queries import managed_recon_doc_ids
from ...ledger import api as ledger


def _pct(a, b) -> float | None:
    return round(float(a) / float(b) * 100, 1) if b else None


async def _reversed_ids(db: AsyncSession) -> set[int]:
    return set((await db.scalars(select(Event.reverses_id).where(Event.etype == "REVERSAL", Event.status == "EFFECTIVE"))).all())


async def _load_materials(db: AsyncSession, ids: set[int]) -> dict[int, Material]:
    if not ids:
        return {}
    return {m.id: m for m in (await db.scalars(select(Material).where(Material.id.in_(ids)))).all()}


async def _load_projects(db: AsyncSession, ids: set[int]) -> dict[int, Project]:
    if not ids:
        return {}
    return {p.id: p for p in (await db.scalars(select(Project).where(Project.id.in_(ids)))).all()}


async def scoped_lines(db: AsyncSession, user: User, include_void: bool = False) -> list[LedgerLine]:
    q = select(LedgerLine).options(noload(LedgerLine.events))
    if not include_void:
        q = q.where(LedgerLine.voided.is_(False))
    ids = await visible_user_ids(db, user)
    if ids is not None:
        q = q.where((LedgerLine.holder_id.in_(ids)) | (LedgerLine.user_id.in_(ids)))
    return list((await db.scalars(q.order_by(LedgerLine.id.desc()))).all())


def _period_since(today: date, period: str) -> tuple[str, datetime | None]:
    p = period if period in ("today", "week", "month", "year", "all") else "year"
    if p == "today":
        return p, datetime.combine(today, datetime.min.time())
    if p == "week":
        return p, datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time())
    if p == "month":
        return p, datetime(today.year, today.month, 1)
    if p == "year":
        return p, datetime(today.year, 1, 1)
    return p, None


def _build_ranking(
    lines: list[LedgerLine],
    calcs: dict,
    all_events: list[Event],
    reversed_ids: set[int],
    projects: dict,
    mats: dict,
    today: date,
    period: str,
) -> dict:
    p_key, since = _period_since(today, period)
    period_events = [
        e for e in all_events
        if e.id not in reversed_ids and (since is None or e.created_at >= since)
    ]
    ev_by_line: dict[int, list[Event]] = defaultdict(list)
    for e in period_events:
        ev_by_line[e.line_id].append(e)

    period_lines = [l for l in lines if since is None or l.created_at >= since or l.id in ev_by_line]
    total_lines = len(period_lines)
    total_active = 0
    total_amount = Decimal(0)
    all_mat_ids: set[int] = set()
    proj_agg: dict[int, dict] = {}
    item_agg: dict[tuple[int, int], dict] = {}

    for l in period_lines:
        c = calcs[l.id]
        is_active = bool(c.balance > 0 and l.signed)
        line_amount = (c.balance * D(l.unit_price or 0)) if is_active else Decimal(0)
        line_evs = ev_by_line.get(l.id, [])
        latest = max([l.created_at, *(e.created_at for e in line_evs)])

        if is_active:
            total_active += 1
            total_amount += line_amount
        all_mat_ids.add(l.material_id)

        proj = projects[l.project_id]
        pa = proj_agg.setdefault(l.project_id, {
            "project_id": l.project_id,
            "project": proj.code,
            "name": proj.name,
            "lines": 0,
            "active": 0,
            "events": 0,
            "materials_set": set(),
            "balance_amount": Decimal(0),
            "latest_at": None,
        })
        pa["lines"] += 1
        if is_active:
            pa["active"] += 1
            pa["balance_amount"] += line_amount
        pa["events"] += len(line_evs)
        pa["materials_set"].add(l.material_id)
        if pa["latest_at"] is None or latest > pa["latest_at"]:
            pa["latest_at"] = latest

        mat = mats[l.material_id]
        ia = item_agg.setdefault((l.project_id, l.material_id), {
            "project_id": l.project_id,
            "project": proj.code,
            "project_name": proj.name,
            "material_id": l.material_id,
            "material_code": mat.code,
            "material": mat.name,
            "unit": mat.unit,
            "lines": 0,
            "active": 0,
            "events": 0,
            "balance": Decimal(0),
            "balance_amount": Decimal(0),
            "latest_at": None,
            "sample_line_id": l.id,
        })
        ia["lines"] += 1
        if is_active:
            ia["active"] += 1
            ia["balance"] += c.balance
            ia["balance_amount"] += line_amount
        ia["events"] += len(line_evs)
        if ia["latest_at"] is None or latest > ia["latest_at"]:
            ia["latest_at"] = latest
            ia["sample_line_id"] = l.id

    proj_list = []
    for pa in proj_agg.values():
        proj_list.append({
            "project_id": pa["project_id"],
            "project": pa["project"],
            "name": pa["name"],
            "lines": pa["lines"],
            "active": pa["active"],
            "events": pa["events"],
            "materials": len(pa["materials_set"]),
            "balance_amount": str(pa["balance_amount"].quantize(Decimal("0.01"))),
            "share": round(pa["lines"] / total_lines * 100, 1) if total_lines else 0.0,
            "latest_at": pa["latest_at"].isoformat(sep=" ") if pa["latest_at"] else None,
        })
    proj_list.sort(key=lambda x: (-x["lines"], -x["events"], x["project"]))

    raw_items = sorted(
        item_agg.values(),
        key=lambda x: (-x["lines"], -x["events"], -(x["latest_at"].timestamp() if x["latest_at"] else 0), x["material_code"]),
    )
    # 保留全局 Top 10 与每个项目的 Top 10，避免大数据量时响应膨胀
    keep_keys: set[tuple[int, int]] = set()
    per_proj: dict[int, int] = defaultdict(int)
    for idx, ia in enumerate(raw_items):
        pid = ia["project_id"]
        if idx < 10 or per_proj[pid] < 10:
            keep_keys.add((pid, ia["material_id"]))
            per_proj[pid] += 1

    item_list = []
    for ia in raw_items:
        if (ia["project_id"], ia["material_id"]) not in keep_keys:
            continue
        item_list.append({
            "project_id": ia["project_id"],
            "project": ia["project"],
            "project_name": ia["project_name"],
            "material_id": ia["material_id"],
            "material_code": ia["material_code"],
            "material": ia["material"],
            "unit": ia["unit"],
            "lines": ia["lines"],
            "active": ia["active"],
            "events": ia["events"],
            "balance": qs(ia["balance"]),
            "balance_amount": str(ia["balance_amount"].quantize(Decimal("0.01"))),
            "latest_at": ia["latest_at"].isoformat(sep=" ") if ia["latest_at"] else None,
            "sample_line_id": ia["sample_line_id"],
        })

    return {
        "period": p_key,
        "since": since.strftime("%Y-%m-%d %H:%M") if since else None,
        "summary": {
            "lines": total_lines,
            "active": total_active,
            "events": len(period_events),
            "projects": len(proj_list),
            "materials": len(all_mat_ids),
            "balance_amount": str(total_amount.quantize(Decimal("0.01"))),
        },
        "projects": proj_list,
        "items": item_list,
    }


def _today_ops(all_events: list[Event], reversed_ids: set[int], start_of_day: datetime) -> list[dict]:
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for e in all_events:
        if e.created_at < start_of_day or e.id in reversed_ids:
            continue
        if e.etype == "CONSUME" and e.is_loss:
            key = ("LOSS", "损耗")
        else:
            key = (e.etype, ledger.etype_name(e.etype))
        counts[key] += 1
    return [
        {"etype": etype, "label": label, "count": cnt}
        for (etype, label), cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0][0]))
    ]


async def dashboard(db: AsyncSession, user: User, period: str = "year") -> dict:
    lines = await scoped_lines(db, user)
    calcs = await ledger.load(db, lines)
    today = clock.today()
    status_cnt: dict[str, int] = defaultdict(int)
    active = overdue = 0
    amount = Decimal(0)
    for l in lines:
        c = calcs[l.id]
        st = ledger.status_of(l, c, today)
        status_cnt[st] += 1
        if c.balance > 0 and l.signed:
            active += 1
            amount += c.balance * D(l.unit_price or 0)
        if st == "S5":
            overdue += 1
    line_ids = [l.id for l in lines]
    reversed_ids = await _reversed_ids(db)
    all_events = list((await db.scalars(select(Event).where(
        Event.line_id.in_(line_ids or [0]),
        Event.status == "EFFECTIVE",
        Event.etype.notin_(("SPLIT_IN", "REVERSAL")),
    ))).all())
    # 代登率：已被冲销的事件不算（误登已更正）
    events = [e for e in all_events if e.etype != "SIGN" and e.id not in reversed_ids]
    projects = await _load_projects(db, {l.project_id for l in lines})
    roots = [l for l in lines if l.level == 1]
    gate = {
        "project_link_rate": _pct(sum(1 for l in roots if projects[l.project_id].source == "ERP"), len(roots)),
        "code_bind_rate": await _code_bind_rate(db, roots),
        "proxy_rate": _pct(sum(1 for e in events if e.is_proxy), len(events)),
    }
    gate["passed"] = (gate["project_link_rate"] in (None, 100.0)
                      and (gate["code_bind_rate"] is None or gate["code_bind_rate"] >= 95)
                      and (gate["proxy_rate"] is None or gate["proxy_rate"] < 10))
    users = {u.id: u for u in (await db.scalars(select(User))).all()}
    mats = await _load_materials(db, {l.material_id for l in lines})
    # 原型「总览看板」：在制结存按项目、需要今天处理、最近流向事件
    by_project: dict[int, dict] = {}
    need_today, scrap_wait = [], 0
    for l in lines:
        c = calcs[l.id]
        st = ledger.status_of(l, c, today)
        if st == "S6" and c.scrap_pending > 0:
            scrap_wait += 1
        if c.balance > 0 and l.signed:
            p = projects[l.project_id]
            b = by_project.setdefault(l.project_id, {"project": p.code, "name": p.name, "lines": 0,
                                                     "balance_amount": Decimal(0)})
            b["lines"] += 1
            b["balance_amount"] += c.balance * D(l.unit_price or 0)
        if st == "S5" or (st == "S6" and c.scrap_pending > 0):
            need_today.append(line_brief(db, l, c, users, mats, projects))
    for b in by_project.values():
        b["balance_amount"] = str(b["balance_amount"].quantize(Decimal("0.01")))
    start_of_day = datetime.combine(today, datetime.min.time())
    today_events = await db.scalar(select(func.count()).select_from(Event).where(
        Event.line_id.in_(line_ids or [0]), Event.created_at >= start_of_day,
        Event.etype.notin_(("SPLIT_IN", "REVERSAL"))))
    recon_open = await db.scalar(
        select(func.count()).select_from(DocRecon).where(
            DocRecon.erp_doc_id.in_(managed_recon_doc_ids()), DocRecon.state != "CLOSED", DocRecon.issue_count > 0
        )
    ) or 0
    recon_pending_close = await db.scalar(
        select(func.count()).select_from(DocRecon).where(
            DocRecon.erp_doc_id.in_(managed_recon_doc_ids()), DocRecon.state == "CONFIRMED"
        )
    ) or 0
    return {
        "today": today.isoformat(),
        "counts": {"lines": len(lines), "active": active, "overdue": overdue,
                   "doc_pending": status_cnt.get("S6", 0), "to_sign": status_cnt.get("S0", 0),
                   "scrap_pending": scrap_wait, "recon_open": recon_open,
                   "recon_pending_close": recon_pending_close, "today_events": today_events,
                   "projects": len(by_project), "balance_amount": str(amount.quantize(Decimal("0.01")))},
        "status": dict(status_cnt),
        "gate": gate,
        "observe": await observe(db, lines, calcs, reversed_ids=reversed_ids),
        "by_project": sorted(by_project.values(), key=lambda x: (-x["lines"], x["project"])),
        "ranking": _build_ranking(lines, calcs, all_events, reversed_ids, projects, mats, today, period),
        "today_ops": _today_ops(all_events, reversed_ids, start_of_day),
        "need_today": need_today[:20],
        "recent_events": await recent_events(db, lines, users, mats),
        "todos": await db.scalar(select(func.count()).select_from(Todo).where(Todo.user_id == user.id, Todo.state == "OPEN")),
    }


async def _code_bind_rate(db: AsyncSession, roots: list[LedgerLine]) -> float | None:
    """码绑定率 = 已绑定实物码的行 / 已签收行。接了仓储后只认仓储条码（签收时扫码绑定），本系统临时码不算。"""
    signed = [l for l in roots if l.signed]
    if not settings.wms_enabled:
        return _pct(sum(1 for l in signed if l.code), len(signed))
    ids = [l.id for l in signed]
    bound = set((await db.scalars(select(MaterialCode.line_id).where(MaterialCode.line_id.in_(ids or [0]),
                                                                     MaterialCode.layer == 1, MaterialCode.source == "WMS"))).all())
    return _pct(sum(1 for l in signed if l.id in bound), len(signed))


async def recent_events(db: AsyncSession, lines: list[LedgerLine], users: dict, mats: dict, limit: int = 10) -> list[dict]:
    """最近流向事件（只增不改，每条都有经手人与时间）。"""
    etype_name = ledger.etype_name

    by_id = {l.id: l for l in lines}
    evs = list((await db.scalars(select(Event).where(Event.line_id.in_(list(by_id) or [0]), Event.status == "EFFECTIVE",
                                                     Event.etype.notin_(("SPLIT_IN", "REVERSAL")))
                                 .order_by(Event.id.desc()).limit(limit))).all())
    allocs: dict[int, list[str]] = {}
    for eid, no in (await db.execute(select(DocAlloc.event_id, ErpDoc.no).join(ErpLine, ErpLine.id == DocAlloc.erp_line_id)
                                     .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                                     .where(DocAlloc.event_id.in_([e.id for e in evs] or [0])))).all():
        allocs.setdefault(eid, [])
        if no not in allocs[eid]:
            allocs[eid].append(no)
    locs = {x.id: x.name for x in (await db.scalars(select(Location))).all()}
    sign_erp_line_ids = sorted({
        by_id[e.line_id].erp_line_id
        for e in evs
        if e.etype == "SIGN" and by_id[e.line_id].erp_line_id
    })
    erp_no_by_line: dict[int, str] = {}
    if sign_erp_line_ids:
        erp_no_by_line = dict(
            (
                await db.execute(
                    select(ErpLine.id, ErpDoc.no)
                    .join(ErpDoc, ErpDoc.id == ErpLine.doc_id)
                    .where(ErpLine.id.in_(sign_erp_line_ids))
                )
            ).all()
        )
    out = []
    for e in evs:
        l = by_id[e.line_id]
        m = mats[l.material_id]
        where = ((locs.get(e.location_id) if e.location_id else None) or (e.extra or {}).get("place")
                 or (users[e.to_user_id].name if e.to_user_id else None))
        erp = None
        if e.etype == "SIGN" and l.erp_line_id:
            erp = erp_no_by_line.get(l.erp_line_id)
        elif e.etype in ("RETURN", "SCRAP"):
            erp = "、".join(allocs.get(e.id, [])) or None
        out.append({"id": e.id, "line_id": l.id, "code": e.code, "etype": e.etype, "etype_name": etype_name(e.etype),
                    "qty": qs(e.qty), "unit": m.unit, "material": m.name, "dest": e.dest, "where": where,
                    "operator": users[e.operator_id].name, "is_proxy": e.is_proxy, "erp_doc_no": erp,
                    "needs_doc": e.etype in ("RETURN", "SCRAP") and e.scrap_mode != "RESIDUE" and not erp,
                    "created_at": e.created_at.isoformat(sep=" ")})
    return out


async def observe(db: AsyncSession, lines: list[LedgerLine], calcs, *, reversed_ids: set[int] | None = None) -> dict:
    today = clock.today()
    recon_total, recon_ok = (
        await db.execute(
            select(
                func.count(),
                func.sum(case(((DocRecon.state == "CLOSED") | (DocRecon.issue_count == 0), 1), else_=0)),
            ).select_from(DocRecon).where(DocRecon.erp_doc_id.in_(managed_recon_doc_ids()))
        )
    ).one()
    # 被冲销的报废退库不再需要退库单，不算进覆盖率分母
    if reversed_ids is None:
        reversed_ids = await _reversed_ids(db)
    scrap_events = [e for e in (await db.scalars(select(Event).where(Event.etype == "SCRAP", Event.status == "EFFECTIVE",
                                                                     Event.scrap_mode == "WHOLE"))).all()
                    if e.id not in reversed_ids]
    alloc = dict((await db.execute(select(DocAlloc.event_id, func.sum(DocAlloc.qty)).group_by(DocAlloc.event_id))).all())
    covered = sum(1 for e in scrap_events if D(alloc.get(e.id, 0)) >= D(e.qty))
    q = quarter_of(today)
    snap = set(await kv_get(db, f"snapshot:overdue:{q}") or [])
    by_id = {l.id: l for l in lines}
    snap = {lid for lid in snap if lid in by_id}  # 分子分母都按本人可见范围（否则组长看到的清理率被别组的行拉低）
    cleared = sum(1 for lid in snap if not ledger.is_overdue(by_id[lid], calcs[lid], today))
    req_times = (await db.execute(select(Requisition.created_at, Requisition.decided_at).where(Requisition.decided_at.is_not(None)))).all()
    in24 = sum(1 for created_at, decided_at in req_times if decided_at - created_at <= timedelta(hours=24))
    issued = sum(D(l.qty) for l in lines if l.level == 1)
    loss = sum(calcs[l.id].loss for l in lines)
    return {
        "recon_close_rate": _pct(int(recon_ok or 0), int(recon_total or 0)),
        "scrap_doc_rate": _pct(covered, len(scrap_events)),
        "overdue_clear_rate": _pct(cleared, len(snap)),
        "approve_24h_rate": _pct(in24, len(req_times)),
        "loss_rate": _pct(loss, issued),
    }


def line_brief(db: AsyncSession, l: LedgerLine, c, users: dict, mats: dict, projects: dict) -> dict:
    return {"id": l.id, "code": l.code, "material": mats[l.material_id].name, "unit": mats[l.material_id].unit,
            "project": projects[l.project_id].code, "holder": users[l.holder_id].name,
            "balance": str(c.balance), "due_date": l.due_date.isoformat(), "status": ledger.status_of(l, c)}


async def weekly_hanging(db: AsyncSession, user: User) -> dict:
    """周报挂账清单。"""
    lines = await scoped_lines(db, user)
    calcs = await ledger.load(db, lines)
    users = {u.id: u for u in (await db.scalars(select(User))).all()}
    mats = await _load_materials(db, {l.material_id for l in lines})
    projects = await _load_projects(db, {l.project_id for l in lines})
    now = clock.now()
    out = {"overdue": [], "hold_30d": [], "doc_pending": [], "lab_pending": [], "level3": []}
    for l in lines:
        c = calcs[l.id]
        st = ledger.status_of(l, c)
        b = line_brief(db, l, c, users, mats, projects)
        if st == "S5":
            out["overdue"].append(b)
        if st == "S3":
            # 从进入暂存 / 外出（最近一次暂存登记）算起；中间更新位置、季度确认、回填结论都不重新计时
            since = max((e.created_at for e in ledger.effective(c.events) if e.etype == "HOLD"), default=None)
            if since and since < now - timedelta(days=30):
                out["hold_30d"].append(b)
        if st == "S6":
            out["doc_pending"].append(b)
    LAB_CONCLUSION_DAYS, lab_pending = ledger.LAB_CONCLUSION_DAYS, ledger.lab_pending

    by_id = {l.id: l for l in lines}
    for e in await lab_pending(db, list(by_id)):
        if e.created_at < now - timedelta(days=LAB_CONCLUSION_DAYS):
            l = by_id[e.line_id]
            b = line_brief(db, l, calcs[l.id], users, mats, projects)
            b.update({"event_id": e.id, "sent_at": e.created_at.isoformat(sep=" "), "qty": qs(e.qty)})
            out["lab_pending"].append(b)
    for t in (await db.scalars(select(Todo).where(Todo.state == "OPEN", Todo.escalated >= 2))).all():
        # 周报取的是原始任务，不能绕过对应的三级督办权限。
        hidden = restricted_alert(user, t)
        out["level3"].append({
            "id": t.id, "title": TERTIARY if hidden else t.title, "owner": users[t.user_id].name,
            "kind": t.kind, "ref_type": t.ref_type, "ref_id": None if hidden else t.ref_id,
            "created_at": t.created_at.isoformat(sep=" "),
        })
    return out


async def project_view(db: AsyncSession, user: User, project_id: int | None = None) -> list[dict]:
    lines = await scoped_lines(db, user)
    if project_id:
        lines = [l for l in lines if l.project_id == project_id]
    calcs = await ledger.load(db, lines)
    projects = await _load_projects(db, {l.project_id for l in lines})
    agg: dict[int, dict] = {}
    for l in lines:
        c = calcs[l.id]
        price = D(l.unit_price or 0)
        a = agg.setdefault(l.project_id, {"project": projects[l.project_id].code, "name": projects[l.project_id].name,
                                          "closed": projects[l.project_id].closed, "lines": 0, "active": 0,
                                          "issued_amount": Decimal(0), "consumed_amount": Decimal(0),
                                          "balance_amount": Decimal(0)})
        a["lines"] += 1
        if l.level == 1:
            a["issued_amount"] += D(l.qty) * price
        a["consumed_amount"] += (c.consumed + c.loss) * price
        a["balance_amount"] += max(c.balance, D(0)) * price
        if c.balance > 0 and l.signed:
            a["active"] += 1
    res = []
    for a in agg.values():
        for k in ("issued_amount", "consumed_amount", "balance_amount"):
            a[k] = str(a[k].quantize(Decimal("0.01")))
        res.append(a)
    return sorted(res, key=lambda x: x["project"])


async def loss_report(db: AsyncSession, user: User) -> dict:
    lines = await scoped_lines(db, user)
    calcs = await ledger.load(db, lines)
    original_ids = {l.user_id for l in lines}
    people = {u.id: u for u in await db.execute(
        select(User.id, User.name, User.emp_no).where(User.id.in_(original_ids))
    )}
    names = Counter(u.name for u in people.values())
    show_emp_no = has_perm(user, "report:monthly", "sys:users")
    mats = await _load_materials(db, {l.material_id for l in lines})
    by_user: dict[int, list] = defaultdict(lambda: [D(0), D(0)])
    by_mat: dict[str, list] = defaultdict(lambda: [D(0), D(0)])
    for l in lines:
        c = calcs[l.id]
        issued = D(l.qty) if l.level == 1 else D(0)
        # 按原使用人归集，不随转交后的当前持有人变化。
        by_user[l.user_id][0] += issued
        by_user[l.user_id][1] += c.loss
        key = f"{mats[l.material_id].code} {mats[l.material_id].name}"
        by_mat[key][0] += issued
        by_mat[key][1] += c.loss
    def quantities(v):
        return {"issued": str(v[0]), "loss": str(v[1]), "rate": _pct(v[1], v[0])}

    persons = []
    for uid, values in sorted(by_user.items(), key=lambda item: (-item[1][1], item[0])):
        person = people.get(uid)
        name = person.name if person else f"#{uid}"
        row = {"user_id": uid, "name": name, **quantities(values)}
        if person and show_emp_no and names[name] > 1 and person.emp_no:
            row["emp_no"] = person.emp_no
        persons.append(row)
    return {"by_user": persons, "by_material": [
        {"name": key, **quantities(values)}
        for key, values in sorted(by_mat.items(), key=lambda item: -item[1][1])
    ]}


async def monthly_lists(db: AsyncSession, period: str) -> dict:
    y, m = map(int, period.split("-"))
    start = datetime(y, m, 1)
    end = datetime(y + (m == 12), m % 12 + 1, 1)
    r06_rows = list(
        (
            await db.scalars(
                select(Requisition)
                .options(noload(Requisition.items))
                .where(Requisition.reason_code == "R06", Requisition.created_at >= start, Requisition.created_at < end)
            )
        ).all()
    )
    self_issue_rows = list(
        (
            await db.scalars(
                select(LedgerLine)
                .options(noload(LedgerLine.events))
                .where(LedgerLine.self_issue.is_(True), LedgerLine.created_at >= start, LedgerLine.created_at < end)
            )
        ).all()
    )
    users = {u.id: u.name for u in (await db.scalars(select(User))).all()}
    proj_ids = {r.project_id for r in r06_rows}
    projects = {p.id: p.code for p in (await _load_projects(db, proj_ids)).values()}
    mat_ids = {l.material_id for l in self_issue_rows}
    mats = {m_obj.id: m_obj.name for m_obj in (await _load_materials(db, mat_ids)).values()}
    r06 = [
        {
            "id": r.id, "no": r.no, "project": projects.get(r.project_id),
            "user": users[r.user_id], "remark": r.remark, "created_at": r.created_at.isoformat(sep=" "),
        }
        for r in r06_rows
    ]
    self_issue = [
        {
            "id": l.id, "code": l.code, "material": mats.get(l.material_id),
            "user": users[l.user_id], "created_at": l.created_at.isoformat(sep=" "),
        }
        for l in self_issue_rows
    ]
    return {"period": period, "r06": r06, "self_issue": self_issue}


async def quarterly_lists(db: AsyncSession, user: User) -> dict:
    """季度盘点抽样（每个项目抽 20% 在制行，至少 1 行）+ 字典使用复盘。"""
    today = clock.today()
    q = quarter_of(today)
    lines = [l for l in await scoped_lines(db, user) if l.signed]
    calcs = await ledger.load(db, lines)
    active = [l for l in lines if calcs[l.id].balance > 0]
    by_proj: dict[int, list] = defaultdict(list)
    for l in active:
        by_proj[l.project_id].append(l)
    rnd = random.Random(q)
    projects = await _load_projects(db, set(by_proj))
    mats = await _load_materials(db, {l.material_id for l in active})
    users = {u.id: u.name for u in (await db.scalars(select(User))).all()}
    sample = []
    for pid, ls in sorted(by_proj.items()):
        k = max(1, round(len(ls) * 0.2))
        for l in rnd.sample(sorted(ls, key=lambda x: x.id), k):
            m_obj = mats.get(l.material_id)
            sample.append({
                "id": l.id, "project": projects[pid].code, "code": l.code,
                "material": m_obj.name if m_obj else None, "unit": m_obj.unit if m_obj else "",
                "holder": users.get(l.holder_id), "balance": str(calcs[l.id].balance),
                "location_id": l.location_id,
            })
    qs = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    usage: dict[str, int] = defaultdict(int)
    reversed_ids = await _reversed_ids(db)
    for e in (await db.scalars(select(Event).where(Event.created_at >= qs, Event.status == "EFFECTIVE"))).all():
        if e.id in reversed_ids:
            continue  # 已冲销的误登不算字典使用
        for code in (e.dest, e.loss_reason, e.scrap_reason):
            if code:
                usage[code] += 1
    for rc in (await db.scalars(select(Requisition.reason_code).where(Requisition.created_at >= qs))).all():
        usage[rc] += 1
    return {"quarter": q, "stocktake_sample": sample, "dict_usage": dict(usage),
            "dict_review": await dict_review(db, usage)}


REVIEW_DICTS = ("DEST", "REASON", "LOSS_REASON", "SCRAP_REASON")


async def dict_review(db: AsyncSession, usage: dict[str, int]) -> list[dict]:
    """蓝图 5.3：每季度复盘字典使用情况，整季零使用或使用率低于 1% 的枚举建议合并或停用。"""
    out = []
    for t in REVIEW_DICTS:
        items = list((await db.scalars(select(DictItem).where(DictItem.dict_type == t, DictItem.active.is_(True))
                                       .order_by(DictItem.sort))).all())
        total = sum(usage.get(i.code, 0) for i in items)
        for i in items:
            n = usage.get(i.code, 0)
            pct = round(n / total * 100, 1) if total else None
            out.append({"dict_type": t, "code": i.code, "name": i.name, "count": n, "pct": pct,
                        "suggest": bool(total) and (n == 0 or (pct is not None and pct < 1))})
    return out

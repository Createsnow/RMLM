"""双轨并行期抽查（蓝图 表 5-1）。

第 1 月旧表与系统双记：每周从当周签收的领用行里随机抽 20 单（不足全抽），由领料专员对照旧表登记
一致 / 不一致；连续两周一致率 ≥ 95% 即满足"并行 → 收口"的退出条件。
"""
import random
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ....core import clock
from ....core.errors import BizError, not_found
from ....db.models import LedgerLine, Material, Project, User
from ....platform.common import kv_get, kv_list, kv_set, qs
from ....platform.policies import require_perm

SAMPLE_SIZE = 20
PASS_RATE = 95.0
PARALLEL_PREFIX = "parallel:"


def week_of(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_range(week: str) -> tuple[datetime, datetime]:
    try:
        y, w = week.split("-W")
        start = date.fromisocalendar(int(y), int(w), 1)
    except (ValueError, TypeError):
        raise BizError("周格式应为 2026-W45")
    s = datetime.combine(start, time.min)
    return s, s + timedelta(days=7)


def list_week(db: Session, week: str) -> list[dict]:
    rows = kv_get(db, f"{PARALLEL_PREFIX}{week}")
    if not isinstance(rows, list):
        return []
    return sorted(rows, key=lambda x: x["id"])


def sample(db: Session, op: User, week: str | None = None) -> list[dict]:
    require_perm(op, "parallel:manage")
    week = week or week_of(clock.today())
    start, end = week_range(week)
    have = list_week(db, week)
    if have:
        return have
    pool = list(db.scalars(select(LedgerLine).where(
        LedgerLine.level == 1, LedgerLine.voided.is_(False), LedgerLine.signed.is_(True),
        LedgerLine.signed_at >= start, LedgerLine.signed_at < end).order_by(LedgerLine.id)))
    if not pool:
        raise BizError(f"{week} 没有新签收的领用行，无需抽查")
    picked = random.Random(week).sample(pool, min(SAMPLE_SIZE, len(pool)))
    all_weeks = kv_list(db, PARALLEL_PREFIX)
    next_id = max((int(r["id"]) for rs in all_weeks.values() if isinstance(rs, list) for r in rs), default=0) + 1
    now_str = clock.now().isoformat(sep=" ")
    rows = []
    for idx, l in enumerate(sorted(picked, key=lambda x: x.id)):
        rows.append({
            "id": next_id + idx,
            "week": week,
            "line_id": l.id,
            "result": None,
            "note": None,
            "checked_by": None,
            "checked_at": None,
            "created_at": now_str,
        })
    kv_set(db, f"{PARALLEL_PREFIX}{week}", rows, updated_by=op.id)
    return rows


def mark(db: Session, op: User, pid: int, result: str, note: str | None) -> dict:
    require_perm(op, "parallel:manage")
    if result not in ("MATCH", "DIFF"):
        raise BizError("比对结果只能是一致或不一致")
    if result == "DIFF" and not (note or "").strip():
        raise BizError("不一致时请写明差在哪里")
    for week, rows in kv_list(db, PARALLEL_PREFIX).items():
        if not isinstance(rows, list):
            continue
        for r in rows:
            if r.get("id") == pid:
                r["result"] = result
                r["note"] = (note or "").strip() or None
                r["checked_by"] = op.id
                r["checked_at"] = clock.now().isoformat(sep=" ")
                kv_set(db, f"{PARALLEL_PREFIX}{week}", rows, updated_by=op.id)
                return r
    raise not_found("抽查记录")


def rows_out(db: Session, rows: list[dict]) -> list[dict]:
    users = {u.id: u.name for u in db.scalars(select(User))}
    out = []
    for r in rows:
        l = db.get(LedgerLine, r["line_id"])
        m, p = db.get(Material, l.material_id), db.get(Project, l.project_id)
        out.append({"id": r["id"], "week": r["week"], "line_id": l.id, "code": l.code, "material": m.name,
                    "material_code": m.code, "qty": qs(l.qty), "unit": m.unit, "project": p.code,
                    "user": users.get(l.user_id), "signed_at": l.signed_at.isoformat(sep=" ") if l.signed_at else None,
                    "result": r.get("result"), "note": r.get("note"), "checked_by": users.get(r.get("checked_by")),
                    "checked_at": r.get("checked_at")})
    return out


def summary(db: Session) -> dict:
    weeks: dict[str, dict] = {}
    for week, rows in sorted(kv_list(db, PARALLEL_PREFIX).items()):
        if not isinstance(rows, list):
            continue
        for r in rows:
            w = weeks.setdefault(r.get("week") or week, {"week": r.get("week") or week, "sampled": 0, "checked": 0, "match": 0})
            w["sampled"] += 1
            if r.get("result"):
                w["checked"] += 1
                w["match"] += r["result"] == "MATCH"
    out = []
    for w in weeks.values():
        w["rate"] = round(w["match"] / w["checked"] * 100, 1) if w["checked"] else None
        w["done"] = w["checked"] == w["sampled"]
        w["pass"] = w["done"] and w["rate"] is not None and w["rate"] >= PASS_RATE
        out.append(w)
    # 退出条件：最近两个完成比对的周连续达标，且这两周相邻
    done = [w for w in out if w["done"]]
    exit_ok = False
    if len(done) >= 2:
        a, b = done[-2], done[-1]
        sa, _ = week_range(a["week"])
        sb, _ = week_range(b["week"])
        exit_ok = a["pass"] and b["pass"] and (sb - sa).days == 7
    return {"weeks": out, "exit_ok": exit_ok, "target": PASS_RATE, "sample_size": SAMPLE_SIZE}

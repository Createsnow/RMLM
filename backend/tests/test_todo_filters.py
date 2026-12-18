"""待办列表在可见范围内筛选、统计类型并分页，首页和铃铛保留旧接口。"""
import asyncio
from datetime import datetime, time, timedelta

from app.core import clock
from app.db import SessionLocal
from app.db.models import Todo


def _seed(*todos):
    async def save():
        async with SessionLocal() as db:
            db.add_all(todos)
            await db.commit()

    asyncio.run(save())


def _page(org, who="a1", **params):
    return org.ok(org.get(who, "/api/todos", params={"page": 1, **params}))


def test_todo_filters_before_limit_and_type_counts_across_pages(org, ref):
    uid = ref.user("a1")
    _seed(
        Todo(user_id=uid, kind="APPROVE", title="审核领料申请 REQ-OLD"),
        Todo(user_id=uid, kind="NOTICE", title="申请已通过", is_notice=True),
        *(Todo(user_id=uid, kind="SIGN", title=f"签收 {i}") for i in range(300)),
    )
    legacy = org.ok(org.get("a1", "/api/todos"))
    assert len(legacy) == 300 and all(t["kind"] == "SIGN" for t in legacy)
    first = _page(org)
    assert first["items"] == legacy[:20]
    assert first["total"] == 302
    assert first["by_kind"] == {"APPROVE": 1, "NOTICE": 1, "SIGN": 300}
    assert list(first["by_kind"]) == ["SIGN", "NOTICE", "APPROVE"]
    last = _page(org, page=16)
    assert [t["kind"] for t in last["items"]] == ["NOTICE", "APPROVE"]
    assert last["by_kind"] == first["by_kind"]
    old = _page(org, kind="APPROVE")
    assert old == {"items": last["items"][1:], "total": 1, "by_kind": first["by_kind"]}
    assert _page(org, q="req-old")["items"] == old["items"]
    assert _page(org, kind="SIGN", page=2, page_size=5)["items"] == legacy[5:10]
    assert _page(org, kind="SIGN", page=16) == {"items": [], "total": 300, "by_kind": first["by_kind"]}
    assert _page(org, kind="ISSUE") == {"items": [], "total": 0, "by_kind": first["by_kind"]}
    assert org.ok(org.get("a1", "/api/todos/count")) == {
        "tasks": 301, "notices": 1, "by_kind": {"APPROVE": 1, "SIGN": 300},
    }


def test_todo_filters_scope_category_and_literal_keyword(org, ref):
    uid, other = ref.user("a1"), ref.user("a2")
    _seed(
        Todo(user_id=uid, kind="SIGN", title="请签收 RM-10%_A/2"),
        Todo(user_id=uid, kind="SIGN", title="请签收 RM-100XA/2"),
        Todo(user_id=uid, kind="NOTICE", title="已签收 RM-10%_A/2", is_notice=True),
        Todo(user_id=uid, kind="APPROVE", title="已审核 RM-10%_A/2", state="DONE"),
        Todo(user_id=other, kind="ISSUE", title="待开单 RM-10%_A/2"),
    )
    query = {"q": "  rm-10%_a/2  "}
    mine = _page(org, **query)
    assert mine["by_kind"] == {"SIGN": 1, "NOTICE": 1}
    assert _page(org, category="task", **query)["by_kind"] == {"SIGN": 1}
    assert _page(org, category="notice", **query)["by_kind"] == {"NOTICE": 1}
    assert _page(org, state="DONE", **query)["by_kind"] == {"APPROVE": 1}
    assert _page(org, state="ALL", **query)["total"] == 3
    for params in ({"scope": "all"}, {"user_id": other}):
        assert org.get("a1", "/api/todos", params={"page": 1, **params, **query}).status_code == 403
    assert _page(org, "admin", scope="all", **query)["by_kind"] == {"SIGN": 1, "NOTICE": 1, "ISSUE": 1}
    person = _page(org, "admin", scope="all", user_id=other, **query)
    assert person["by_kind"] == {"ISSUE": 1} and person["items"][0]["user_id"] == other


def test_todo_due_and_created_date_boundaries(org, ref):
    uid = ref.user("a1")
    now = clock.now()
    start = datetime.combine(now.date(), time.min)
    tomorrow = start + timedelta(days=1)
    second = timedelta(seconds=1)
    _seed(
        Todo(user_id=uid, kind="APPROVE", title="已过期", due_at=now - second, created_at=start - second),
        Todo(user_id=uid, kind="APPROVE", title="当前", due_at=now, created_at=start),
        Todo(user_id=uid, kind="APPROVE", title="今晚", due_at=tomorrow - second, created_at=tomorrow - second),
        Todo(user_id=uid, kind="APPROVE", title="明天", due_at=tomorrow, created_at=tomorrow),
        Todo(user_id=uid, kind="OVERDUE", title="物料超期", created_at=now),
    )
    assert [t["title"] for t in _page(org, due="late")["items"]] == ["已过期"]
    today = _page(org, due="today")["items"]
    assert [t["title"] for t in today] == ["今晚", "当前"]
    assert all(not t["overdue"] for t in today)
    assert [t["title"] for t in _page(org, due="future")["items"]] == ["明天"]
    assert [t["title"] for t in _page(org, due="none")["items"]] == ["物料超期"]
    day = now.date().isoformat()
    window = _page(org, created_from=day, created_to=day, kind="APPROVE")
    assert window == {"items": today, "total": 2, "by_kind": {"APPROVE": 2, "OVERDUE": 1}}
    assert _page(org, created_from=day, due="late") == {"items": [], "total": 0, "by_kind": {}}
    assert _page(org, created_to=day, due="future")["total"] == 0


def test_todo_filter_invalid_parameters(org):
    for params in ({"page": 0}, {"page_size": 0}, {"page_size": 301}, {"q": "x" * 256},
                   {"category": "unknown"}, {"due": "unknown"}, {"created_to": "2026-02-30"}):
        assert org.get("a1", "/api/todos", params=params).status_code == 422
    assert org.get("a1", "/api/todos?state=DONE&due=late").status_code == 400
    assert org.get("a1", "/api/todos?created_from=2026-11-02&created_to=2026-11-01").status_code == 400

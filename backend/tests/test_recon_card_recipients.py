"""对账企微收件范围。使用独立内存库和本地收件箱，不访问企业微信。"""
from datetime import date, datetime
import json

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.config import settings
from app.core.errors import BizError
from app.db.models import DocAlloc, DocRecon, ErpDoc, ErpLine, Event, LedgerLine, Requisition, SysSetting, Todo, User
from app.db.schema import ensure_schema_async
from app.modules.recon import routes
from app.modules.recon.services import recon
from app.platform import hooks, wecom
from app.platform.wecom import recon_card as cards


class Inbox:
    def __init__(self):
        self.sent = {}

    async def send_card(self, userids, title, desc, url, btntxt="查看"):
        assert len(userids) == 1
        self.sent.setdefault(userids[0], []).append(title + "\n" + desc)

    async def close(self):
        pass


@pytest_asyncio.fixture
async def db(monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 11, 2, 9))
    monkeypatch.setattr(hooks, "_recon_view_filter", recon.build_view_filter)
    for key in ("wecom_corp_id", "wecom_agent_id", "wecom_secret", "jwt_secret"):
        monkeypatch.setattr(settings, key, "test-only")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await ensure_schema_async(engine)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            for uid, role in enumerate(("KEEPER", "KEEPER", "FINANCE", "USER", "APPROVER", "ADMIN"), 1):
                session.add(User(id=uid, username=f"u{uid}", name=f"测试{uid}", password_hash="-",
                                 roles=f"USER,{role}", wecom_userid=f"wx{uid}"))
            # 前两张单据各有一位实际绑定人，第三张由系统自动配单，属于公共池。
            today = date(2026, 11, 2)
            for i, handler in enumerate((1, 2, None), 1):
                session.add_all([
                    Requisition(id=i, no=f"REQ{i}", user_id=4, created_by=4, reason_code="R01",
                                project_id=1, remark="", expected_return=today),
                    ErpDoc(id=i, no=f"LL-{i}", source="API", doc_type="LL", doc_date=today),
                    ErpLine(id=i, doc_id=i, line_no=1, material_id=1, qty=2),
                    LedgerLine(id=i, erp_line_id=i, requisition_id=i, code=f"L{i}", project_id=1,
                               user_id=4, holder_id=4, issued_by=handler, material_id=1, qty=1, due_date=today),
                    DocRecon(id=10+i, erp_doc_id=i, erp_doc_no=f"LL-{i}", doc_type="LL",
                             period="2026-11", issue_count=1),
                ])
            await session.flush()
            yield session
    finally:
        await engine.dispose()


def task(i, uid, *, level=1, kind="RECON_CONFIRM"):
    return Todo(user_id=uid, kind=kind, title=f"核对 LL-{i}", ref_type="docrecon", ref_id=10+i,
                level=level, push_state="PENDING")


@pytest.mark.asyncio
@pytest.mark.parametrize("scene", ["claim", "resolve"])
@pytest.mark.parametrize("role, error", [("USER", "全员默认岗位"), ("WAREHOUSE", "不支持"), ("MANAGER", "不支持")])
async def test_reject_unsafe_role_and_stop_saved_scene(db, scene, role, error):
    cfg = cards.normalize_config({
        "enabled": True, "recipient_mode": "custom", f"{scene}_roles": [role, "KEEPER"],
        "extra_user_ids": [3], "scenes": {"claim": scene == "claim", "resolve": scene == "resolve"},
        "skip_when_empty": False,
    })
    with pytest.raises(BizError, match=error):
        await cards.save_config(db, 6, cfg)
    with pytest.raises(BizError, match=error):
        await cards.preview_digest(db, cfg)
    if scene == "resolve":
        (await db.get(DocRecon, 11)).state = "CONFIRMED"
    row = SysSetting(key=cards.CONFIG_KEY, value=json.dumps(cfg))
    db.add(row)
    await db.flush()
    status = await cards.status(db)
    assert status["blocked_scenes"] == [scene]
    catalog = (await wecom.card_policy_status(db))["catalog"]
    paused = next(x for x in catalog if x["channel"] == "recon" and x["code"] == scene)
    assert paused["effective_mode"] == "OFF" and "已暂停" in paused["recipients"]
    assert "USER" not in {r["code"] for r in status["options"]["roles"]}
    assert status["recipient_warnings"] and role in status["config"][f"{scene}_roles"]
    preview = await cards.preview_digest(db)
    assert preview["recipient_warnings"] == status["recipient_warnings"]
    assert preview["messages"] == [] and preview["skip_reason"]
    inbox = Inbox()
    assert (await cards.send_digest(db, client=inbox))["sent"] == 0
    row.value = json.dumps({**cfg, "mode": "realtime"})
    t = task(1, 1, kind="RECON_CLOSE" if scene == "resolve" else "RECON_CONFIRM")
    db.add(t)
    await db.flush()
    assert await cards.realtime_action(db, t) == "SKIP"
    await cards.send_realtime_todos(db, [t], client=inbox)
    assert t.push_state is None and not inbox.sent


@pytest.mark.asyncio
@pytest.mark.parametrize("kinds", [["LL_UNBOUND", "UNBOUND"], "LL_UNBOUND"])
async def test_unsupported_diff_code_blocks_all_scenes_without_rewriting_stored_config(db, kinds):
    cfg = {
        "enabled": True, "diff_kinds": kinds, "extra_user_ids": [3],
        "skip_when_empty": False, "scenes": {"claim": True, "resolve": True, "escalate": True},
    }
    with pytest.raises(BizError, match="差异类型"):
        await cards.save_config(db, 6, cfg)
    (await db.get(DocRecon, 12)).state = "CONFIRMED"
    row = SysSetting(key=cards.CONFIG_KEY, value=json.dumps(cfg))
    tasks = [task(1, 1), task(2, 3, kind="RECON_CLOSE"), task(3, 3, level=2)]
    db.add_all([row, *tasks])
    await db.flush()
    status = await cards.status(db)
    assert set(status["blocked_scenes"]) == set(cards.SCENE_LABELS)
    assert "LL_UNBOUND" in status["config"]["diff_kinds"]
    assert (await cards.preview_digest(db))["messages"] == []
    inbox = Inbox()
    assert (await cards.send_digest(db, client=inbox))["sent"] == 0
    assert json.loads(row.value) == cfg
    row.value = json.dumps({**cfg, "mode": "realtime"})
    await db.flush()
    for t in tasks:
        assert await cards.realtime_action(db, t) == "SKIP"
    await cards.send_realtime_todos(db, tasks, client=inbox)
    assert all(t.push_state is None for t in tasks) and not inbox.sent


@pytest.mark.asyncio
async def test_digest_preview_and_manual_send_use_each_document_scope(db):
    cfg = {
        "enabled": True, "recipient_mode": "custom", "claim_roles": ["KEEPER"],
        "claim_user_ids": [3, 4], "extra_user_ids": [1, 3, 5, 6],
    }
    preview = await cards.preview_digest(db, cfg, reviewer_id=6)
    by_user = {m["user_id"]: m for m in preview["messages"]}
    assert {uid: m["claim_count"] for uid, m in by_user.items()} == {1: 2, 2: 2, 3: 3, 6: 3}
    # 两位经手人各有一张不可见的单据，申请人和纯审核人没有任何单据权限。
    assert preview["excluded_recipient_count"] == 4
    inbox = Inbox()
    await cards.send_digest(db, force=True, draft_config=cfg, confirm_token=preview["confirm_token"], client=inbox)
    assert set(inbox.sent) == {"wx1", "wx2", "wx3", "wx6"}
    assert "LL-2" not in inbox.sent["wx1"][0] and "LL-1" not in inbox.sent["wx2"][0]
    assert all(len(messages) == 1 and "LL-3" in messages[0] for messages in inbox.sent.values())


@pytest.mark.asyncio
async def test_default_recipients_and_escalation_follow_live_access(db):
    (await db.get(DocRecon, 12)).state = "CONFIRMED"
    (await db.get(DocRecon, 13)).owner_id = 2
    db.add_all([task(1, 5, level=2), task(1, 3, level=2)])
    await db.flush()
    payload = await cards.preview_digest(db, {"extra_user_ids": [2]})
    by_user = {m["user_id"]: m for m in payload["messages"]}
    assert set(by_user) == {1, 2, 3}
    assert by_user[1]["claim_count"] == 1 and by_user[2]["claim_count"] == 1
    assert "LL-1" not in by_user[2]["description"]
    assert by_user[3]["escalate_count"] == 1 and by_user[2]["escalate_count"] == 0
    assert {uid for uid, m in by_user.items() if m["resolve_count"]} == {2, 3}
    # 关账复核岗空岗时才兜底给管理员，个人抄送继续遵守逐单可见范围。
    (await db.get(User, 3)).active = False
    await db.flush()
    preview = await cards.preview_digest(db, {"extra_user_ids": [2]})
    assert {m["user_id"] for m in preview["messages"] if m["resolve_count"]} == {2, 6}


@pytest.mark.asyncio
async def test_realtime_filters_before_folding_and_rechecks_queued_recipients(db, monkeypatch):
    cfg = {
        "enabled": True, "mode": "realtime", "recipient_mode": "custom", "claim_roles": ["KEEPER"],
        "extra_user_ids": [1, 3, 4], "realtime_max_per_run": 1,
    }
    await cards.save_config(db, 6, cfg)
    todos = [task(1, 1), task(2, 2), task(3, 1), task(3, 2)]
    db.add_all(todos)
    await db.flush()
    calls = []
    compute = recon._compute_all

    async def counted(*args, **kwargs):
        calls.append(kwargs["handler_doc_ids"])
        return await compute(*args, **kwargs)

    monkeypatch.setattr(recon, "_compute_all", counted)
    inbox = Inbox()
    await cards.send_realtime_todos(db, todos, client=inbox)
    assert calls == [{1, 2, 3}]
    assert set(inbox.sent) == {"wx1", "wx2", "wx3"}
    assert "LL-2" not in inbox.sent["wx1"][0] and "LL-1" not in inbox.sent["wx2"][0]
    assert "另有 3 条" in inbox.sent["wx3"][0]
    assert all(len(messages) == 1 for messages in inbox.sent.values())

    await cards.save_config(db, 6, {"enabled": True, "mode": "realtime"})
    queued = [task(1, 1), task(1, 2), task(1, 5, level=2), task(9, 3)]
    db.add_all(queued)
    (await db.get(LedgerLine, 1)).issued_by = 2
    await db.flush()
    actual = Inbox()
    await cards.send_realtime_todos(db, queued, client=actual)
    assert set(actual.sent) == {"wx2"}
    assert [t.push_state for t in queued] == [None, "SENT", None, None]


@pytest.mark.asyncio
async def test_return_handler_and_confirmation_match_recon_listing(db):
    db.add_all([
        ErpDoc(id=4, no="TL-4", source="API", doc_type="TL", doc_date=clock.today(), received_by=2),
        ErpLine(id=4, doc_id=4, line_no=1, material_id=1, qty=1, src_bill_no="LL-1"),
        LedgerLine(id=5, root_id=2, level=2, requisition_id=2, code="L5", project_id=1,
                   user_id=4, holder_id=4, material_id=1, qty=1, due_date=clock.today()),
        Event(id=5, line_id=5, etype="RETURN", qty=1, operator_id=4, holder_id=4),
        DocAlloc(erp_line_id=4, event_id=5, qty=1, created_by=1),
    ])
    (await db.get(DocRecon, 13)).confirmed_by = 1
    await db.flush()
    rows = [await db.get(DocRecon, i) for i in (11, 12, 13)]
    can_view = await hooks.recon_view_filter(db, rows)
    for uid in (1, 2, 3, 6):
        user = await db.get(User, uid)
        for row in rows:
            visible = await recon.list_doc_recons(db, user, skip_sync=True, record_id=row.id)
            assert can_view(user, row.id) == bool(visible)
    assert can_view(await db.get(User, 2), 11)
    assert not can_view(await db.get(User, 2), 13)
    assert can_view(await db.get(User, 1), 12)
    db.add(Event(line_id=5, etype="REVERSAL", reverses_id=5, operator_id=4, holder_id=4))
    await db.flush()
    can_view = await hooks.recon_view_filter(db, [rows[1]])
    assert not can_view(await db.get(User, 1), 12)


@pytest.mark.asyncio
async def test_both_manual_routes_recheck_scope_even_if_counts_do_not_change(db, monkeypatch):
    admin = await db.get(User, 6)
    inbox = Inbox()
    monkeypatch.setattr(wecom, "make_client", lambda: inbox)
    cfg = {"enabled": True, "recipient_mode": "custom", "claim_roles": ["KEEPER"], "extra_user_ids": [4]}
    state = await routes.get_wecom_card_policy(user=admin, db=db)
    draft = {"recon": cfg, "policy": state["policy"], "revision": state["revision"]}
    await routes.preview_save_impact(draft, user=admin, db=db)
    await routes.save_wecom_card_policy(draft, user=admin, db=db)
    request = {"channel": "recon", "config": cfg}
    preview = await routes.preview_wecom_card_policy(request, user=admin, db=db)
    assert preview["recipient_count"] == 2 and preview["excluded_recipient_count"] == 3
    with pytest.raises(BizError, match="预览"):
        await routes.send_wecom_card_policy_now(request, user=admin, db=db)

    # 交换两位经手人。收件人和各自条数不变，但预览的卡片内容已失效。
    (await db.get(LedgerLine, 1)).issued_by = 2
    (await db.get(LedgerLine, 2)).issued_by = 1
    await db.flush()
    confirm = {"confirm_token": preview["confirm_token"], "confirm_manual": True}
    with pytest.raises(BizError, match="预览"):
        await routes.send_recon_card_push_now({**cfg, **confirm}, user=admin, db=db)
    assert not inbox.sent
    preview = await routes.preview_recon_card_push(cfg, user=admin, db=db)
    confirm["confirm_token"] = preview["confirm_token"]
    result = await routes.send_wecom_card_policy_now({**request, **confirm}, user=admin, db=db)
    assert result["result"]["sent"] == 2 and set(inbox.sent) == {"wx1", "wx2"}
    assert "LL-1" not in inbox.sent["wx1"][0] and "LL-2" not in inbox.sent["wx2"][0]

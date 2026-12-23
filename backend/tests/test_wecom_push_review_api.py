"""企微推送后台的手发确认、保存影响、并发保护和申请流程试算。"""
import asyncio
from copy import deepcopy
from datetime import timedelta

from sqlalchemy import select

from app import db as dbmod
from app.core import clock
from app.db.models import Todo, User

from .helpers import make_req
from .test_recon_card_push import _bind_wecom_users, wx_card


POLICY = "/api/wecom/card-policy"


def _add_todos(*items):
    async def run():
        async with dbmod.SessionLocal() as db:
            db.add_all(items)
            await db.commit()

    asyncio.run(run())


def _tasks():
    async def run():
        async with dbmod.SessionLocal() as db:
            return (await db.execute(
                select(Todo.id, Todo.kind, User.name, Todo.state, Todo.push_state, Todo.push_tries, Todo.wecom_todo_id)
                .join(User, Todo.user_id == User.id).order_by(Todo.id)
            )).all()

    return asyncio.run(run())


def test_manual_send_requires_current_preview_and_explicit_confirmation(org, ref, wx_card):
    """关闭自动推送仍能手发，但凭据必须与管理员、名单、通道、草稿及事项一致。"""
    _bind_wecom_users(ref, {"a1": "wx.a1", "admin": "wx.admin"})
    _add_todos(Todo(user_id=ref.user("a1"), kind="OVERDUE", title="逾期待办", ref_type="line", ref_id=1))
    initial = org.ok(org.get("admin", POLICY))
    config = {**initial["policy"]["ledger_alerts"], "enabled": False, "mode": "realtime",
              "extra_user_ids": [ref.user("admin")]}
    draft = {"channel": "ledger_alerts", "config": config}
    preview_url, send_url = POLICY + "/preview", POLICY + "/send-now"
    assert org.post("keeper", preview_url, draft).status_code == 403
    assert org.post("keeper", send_url, draft).status_code == 403
    assert org.post("admin", send_url, draft).status_code == 409
    preview = org.ok(org.post("admin", preview_url, draft))
    assert preview["auto_enabled"] is False and preview["mode"] == "realtime"
    assert preview["recipient_count"] == 2 and preview["cc_names"] == ["管理员"]
    token = preview["confirm_token"]
    confirmed = {**draft, "confirm_manual": True, "confirm_token": token}
    assert org.post("admin", send_url, {**draft, "confirm_token": token}).status_code == 409
    assert org.post("admin2", send_url, confirmed).status_code == 409
    assert org.post("admin", send_url, {**confirmed, "confirm_token": token + "0"}).status_code == 409
    assert org.post("admin", send_url, {**confirmed, "channel": "erp_alerts", "config": {}}).status_code == 409
    changed = {**config, "title_prefix": "【新标题】"}
    assert org.post("admin", send_url, {**confirmed, "config": changed}).status_code == 409
    _bind_wecom_users(ref, {"a1": "wx.rebound"})
    assert org.post("admin", send_url, confirmed).status_code == 409
    _bind_wecom_users(ref, {"a1": "wx.a1"})
    clock.advance(timedelta(minutes=10))
    assert org.post("admin", send_url, confirmed).status_code == 409
    confirmed["confirm_token"] = org.ok(org.post("admin", preview_url, draft))["confirm_token"]
    _add_todos(Todo(user_id=ref.user("a1"), kind="OVERDUE", title="新增待办", ref_type="line", ref_id=2))
    assert org.post("admin", send_url, confirmed).status_code == 409
    assert wx_card.sent == []
    confirmed["confirm_token"] = org.ok(org.post("admin", preview_url, draft))["confirm_token"]
    clock.advance(timedelta(minutes=9, seconds=59))
    result = org.ok(org.post("admin", send_url, confirmed))
    assert result["result"]["manual"] and result["result"]["sent"] == 2
    assert sorted(c[0][0] for c in wx_card.sent) == ["wx.a1", "wx.admin"]
    assert result["status"]["revision"] == initial["revision"]
    assert result["status"]["channels"]["ledger_alerts"]["last_run_at"] is None


def test_review_of_saved_settings_tracks_actual_policy_and_skips_reserved_ids(org, ref, wx_card):
    _bind_wecom_users(ref, {"a1": "wx.a1", "a2": "@all"})
    _add_todos(*[
        Todo(user_id=ref.user(who), kind="OVERDUE", title="预警", ref_type="line", ref_id=i)
        for i, who in enumerate(("a1", "a2"), 1)
    ])
    args = {"channel": "ledger_alerts"}
    preview = org.ok(org.post("admin", POLICY + "/preview", args))
    assert preview["recipient_count"] == 1 and preview["messages"][0]["wecom_userid"] == "wx.a1"
    assert [u["user_id"] for u in preview["unlinked_recipients"]] == [ref.user("a2")]
    settings = org.ok(org.get("admin2", POLICY))
    settings["policy"]["ledger_alerts"]["enabled"] = False
    org.ok(org.put("admin2", POLICY, {"policy": settings["policy"], "revision": settings["revision"]}))
    stale = {**args, "confirm_token": preview["confirm_token"], "confirm_manual": True}
    assert org.post("admin", POLICY + "/send-now", stale).status_code == 409
    assert wx_card.sent == []


def test_save_impact_is_read_only_and_stale_revision_cannot_overwrite(org, ref, wx_card):
    """试算与实际清理相符，过期草稿不得覆盖其他管理员的修改，也不能改变待办。"""
    _bind_wecom_users(ref, {"lead_a": "wx.lead_a", "admin": "wx.admin"})
    _add_todos(
        Todo(user_id=ref.user("lead_a"), kind="APPROVE", title="审核", push_state="PENDING"),
        Todo(user_id=ref.user("admin"), kind="SYNC_FAIL", title="同步异常", push_state="PENDING"),
    )
    initial = org.ok(org.get("admin", POLICY))
    previous = _tasks()
    original = {"revision": initial["revision"], "policy": initial["policy"], "recon": initial["recon"]["config"]}
    draft = deepcopy(original)
    draft["policy"]["realtime_todos"]["kinds"]["APPROVE"] = False
    draft["policy"]["ops_alerts"].update(window_enabled=True, window_start="10:00", window_end="17:00",
                                          outside_window_policy="defer")
    assert org.post("keeper", POLICY + "/save-impact", draft).status_code == 403
    impact = org.ok(org.post("admin", POLICY + "/save-impact", draft))
    assert impact["cleared"] == impact["deferred"] == 1
    assert impact["by_channel"] == {"realtime_todos": 1}
    assert _tasks() == previous
    assert org.ok(org.get("admin", POLICY))["revision"] == original["revision"]
    saved = org.ok(org.put("admin", POLICY, draft))
    assert saved["cleanup"] == impact
    assert saved["revision"] != original["revision"]
    tasks = _tasks()
    assert [(t.kind, t.state, t.push_state) for t in tasks] == [
        ("APPROVE", "OPEN", None), ("SYNC_FAIL", "OPEN", "WAIT"),
    ]
    assert org.put("admin2", POLICY, original).status_code == 409
    assert org.ok(org.get("admin", POLICY))["revision"] == saved["revision"]
    # 旧入口修改独立的对账配置也要使总控页面的历史草稿失效。
    draft["revision"] = saved["revision"]
    org.ok(org.put("admin2", "/api/recon/card-push/settings", {"title_prefix": "【新对账规则】"}))
    assert org.put("admin", POLICY, draft).status_code == 409
    current = org.ok(org.get("admin", POLICY))
    assert current["recon"]["config"]["title_prefix"] == "【新对账规则】"
    assert current["policy"] == saved["policy"]
    assert _tasks() == tasks and wx_card.sent == []


def test_flow_preview_matches_recipients_without_creating_todos(org, ref, wx_card):
    """按申请号或最新申请试算，主审、代理和审核岗重叠时同人只列一次。"""
    url = POLICY + "/flow-preview"
    assert org.get("a1", url).status_code == 403
    assert org.get("keeper", url).status_code == 403
    assert org.ok(org.get("admin", url))["rows"] == []
    _bind_wecom_users(ref, {"a1": "wx.a1", "lead_a": "wx.lead_a", "head": "wx.head", "keeper": "wx.keeper"})
    org.ok(org.post("admin", "/api/delegates", {
        "principal_id": ref.user("lead_a"), "agent_id": ref.user("head"),
        "start_at": (clock.now() - timedelta(hours=1)).isoformat(),
        "end_at": (clock.now() + timedelta(hours=1)).isoformat(),
    }))
    req = make_req(org, ref)
    original = _tasks()
    target = {t.name for t in original if t.kind == "APPROVE"}
    flow = org.ok(org.get("admin", url))
    assert flow["no"] == req["no"] and flow["applicant"] == "组员甲一"
    rows = {row["label"]: row for row in flow["rows"]}
    submit = rows["提交或重提"]
    assert submit["linked"] == ["组长甲", "负责人"] and submit["unlinked"] == ["副总"]
    assert set(submit["linked"] + submit["unlinked"]) == target
    for label in ("本人修改备注", "接单"):
        assert rows[label]["linked"] == rows[label]["unlinked"] == []
    assert rows["代改申请"]["linked"] == ["组员甲一"]
    assert rows["待审满 4 小时"]["linked"] == ["组长甲", "负责人"]
    assert rows["待审满 24 小时"]["linked"] == ["负责人"]
    assert rows["通过后待开单"]["linked"] == ["领料对账员"]
    assert rows["待开单满 48 小时"]["linked"] == ["负责人"]
    assert rows["待开单满 3 天"]["unlinked"] == ["副总"]
    assert rows["待开单满 3 天"]["linked"] == ["负责人"]
    assert _tasks() == original and wx_card.sent == []
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    another = make_req(org, ref, who="b1")
    before_lookup = _tasks()
    assert org.ok(org.get("admin", url))["no"] == another["no"]
    selected = org.ok(org.get("admin", url, params={"no": req["no"]}))
    assert selected["no"] == req["no"]
    release = next(row for row in selected["rows"] if row["label"] == "释放接单")
    assert release["linked"] == release["unlinked"] == []
    missing = org.ok(org.get("admin", url, params={"no": "UNKNOWN"}))
    assert missing["rows"] == [] and missing["reason"]
    assert _tasks() == before_lookup and wx_card.sent == []

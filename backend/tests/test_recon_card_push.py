"""单据对账企微消息卡网页配置：默认关闭、权限边界、参数校验、实时时段顺延/跳过/折叠、定时汇总与手动测试。"""
import asyncio
from datetime import datetime

import pytest
from sqlalchemy import select

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.db.models import DocRecon, Todo, User
from app.modules.ops.services import jobs
from app.platform import wecom

from .helpers import make_req
from .recon_helpers import partial_issue


class FakeCardWeCom:
    def __init__(self):
        self.sent: list[tuple[list[str], str, str, str, str]] = []
        self.fail = False

    async def send_card(self, userids, title, desc, url, btntxt="查看"):
        if self.fail:
            raise wecom.WeComError("企业微信接口错误 81013：user invalid")
        self.sent.append((list(userids), title, desc, url, btntxt))
        return {"errcode": 0, "errmsg": "ok"}

    async def close(self):
        pass


@pytest.fixture
def wx_card(monkeypatch):
    monkeypatch.setattr(settings, "wecom_corp_id", "ww-test")
    monkeypatch.setattr(settings, "wecom_agent_id", "1000002")
    monkeypatch.setattr(settings, "wecom_secret", "s")
    monkeypatch.setattr(settings, "public_url", "https://rmlm.example.com")
    fake = FakeCardWeCom()
    monkeypatch.setattr(wecom, "make_client", lambda: fake)
    return fake


def _bind_wecom_users(ref, mapping: dict[str, str]) -> None:
    user_ids = {ref.user(uname): wx_uid for uname, wx_uid in mapping.items()}

    async def _run() -> None:
        async with dbmod.SessionLocal() as db:
            for uid, wx_uid in user_ids.items():
                (await db.get(User, uid)).wecom_userid = wx_uid
            await db.commit()

    asyncio.run(_run())


def test_default_disabled_keeps_todos_and_other_wecom_pushes(org, ref, wx_card):
    """默认关闭对账提醒消息卡：站内待办与其他业务（如领料审核）企微消息卡完全不受影响；仅系统管理员可修改配置。"""
    _bind_wecom_users(ref, {"keeper": "wx.keeper", "fin": "wx.fin", "admin": "wx.admin", "lead_a": "wx.lead_a"})

    assert org.get("a1", "/api/recon/card-push/settings").status_code == 403
    assert org.put("a1", "/api/recon/card-push/settings", {"enabled": True}).status_code == 403
    assert org.get("keeper", "/api/recon/card-push/settings").status_code == 200
    assert org.get("fin", "/api/recon/card-push/settings").status_code == 200
    assert org.put("keeper", "/api/recon/card-push/settings", {"enabled": True}).status_code == 403
    assert org.put("fin", "/api/recon/card-push/settings", {"enabled": True}).status_code == 403
    assert org.post("fin", "/api/recon/card-push/preview", {}).status_code == 403
    assert org.post("fin", "/api/recon/card-push/send-now", {}).status_code == 403

    st = org.ok(org.get("admin", "/api/recon/card-push/settings"))
    assert st["configured"] is True
    assert st["config"]["enabled"] is False
    assert st["config"]["mode"] == "digest"

    # 制造单据对账异常并确认对账：站内 RECON_CONFIRM / RECON_CLOSE 待办照常生成，默认关闭时不推企微卡
    ll = partial_issue(org, ref, qty=5)
    org.ok(org.post("keeper", "/api/recon/run"))
    rec = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ll["no"])
    assert any(t["kind"] == "RECON_CONFIRM" and t["ref_id"] == rec["id"] for t in org.ok(org.get("keeper", "/api/todos")))
    org.ok(org.post("keeper", f"/api/recon/docs/{rec['id']}/confirm"))
    assert any(t["kind"] == "RECON_CLOSE" and t["ref_id"] == rec["id"] for t in org.ok(org.get("fin", "/api/todos")))

    async def _check_recon_disabled() -> None:
        async with dbmod.SessionLocal() as db:
            recon_todos = list((await db.scalars(select(Todo).where(Todo.ref_type == "docrecon"))).all())
            assert recon_todos and all(t.push_state is None for t in recon_todos)
            assert await wecom.push_pending(db) == {"sent": 0, "failed": 0}
            await db.commit()

    asyncio.run(_check_recon_disabled())
    assert wx_card.sent == []

    # 非对账业务（领料申请审核待办）企微推送完全不受影响
    req = make_req(org, ref, who="a1")

    async def _check_approve_push() -> None:
        async with dbmod.SessionLocal() as db:
            t = await db.scalar(select(Todo).where(Todo.kind == "APPROVE", Todo.ref_id == req["id"]))
            assert t is not None and t.push_state == "PENDING"
            assert await wecom.push_pending(db) == {"sent": 1, "failed": 0}
            await db.commit()

    asyncio.run(_check_approve_push())
    assert len(wx_card.sent) == 1 and wx_card.sent[0][0] == ["wx.lead_a"]


def test_config_validation(org):
    """网页配置提交严格校验时间格式、星期、环节、差异类型、跳转路径与自定义接收人。"""
    base = org.ok(org.get("admin", "/api/recon/card-push/settings"))["config"]

    def bad(patch, keyword):
        r = org.put("admin", "/api/recon/card-push/settings", {**base, **patch})
        assert r.status_code == 400 and keyword in r.json()["detail"], (r.status_code, r.text)

    bad({"window_start": "25:00"}, "时间格式")
    bad({"weekdays": []}, "生效星期")
    bad({"schedule_type": "daily_times", "daily_times": []}, "时间点")
    bad({"daily_times": ["9:0"]}, "时间点格式")
    bad({"interval_minutes": 10}, "推送间隔")
    bad({"link_path": "https://evil.example.com"}, "站内路径")
    bad({"btn_text": "按钮文案太长超过八个字了"}, "按钮文案")
    bad({"enabled": True, "scenes": {"claim": False, "resolve": False, "escalate": False}}, "触发环节")
    bad({"enabled": True, "diff_kinds": []}, "差异类型")
    bad({"enabled": True, "recipient_mode": "custom", "claim_roles": [], "claim_user_ids": [], "extra_user_ids": []}, "待")
    bad({"extra_user_ids": [999999]}, "不存在")


def test_realtime_mode_window_defer_skip_filters_and_wecom_client(org, ref, wx_card):
    """实时模式：时段外顺延（WAIT）不阻塞普通待办、入窗自动补发、已平自动放弃、跳过策略、环节与异常类型过滤、企微内绑定/兜底同步受控。"""
    _bind_wecom_users(ref, {"keeper": "wx.keeper", "fin": "wx.fin", "admin": "wx.admin", "lead_a": "wx.lead_a"})

    # 1. 开启实时模式：周一~周五 09:00~18:00，非时段顺延，自定义前缀/按钮/路径
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "realtime",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "outside_window_policy": "defer",
        "scenes": {"claim": True, "resolve": True, "escalate": True},
        "diff_kinds": ["UNBOUND", "QTY_MISMATCH"],
        "recipient_mode": "default",
        "title_prefix": "【对账预警】",
        "btn_text": "去处理",
        "link_path": "/recon?tab=docs",
    }))

    # 周一 22:00（允许时段外）产生单据异常：进入 WAIT，不立刻发卡
    clock.set_now(datetime(2026, 11, 2, 22, 0, 0))
    ll1 = partial_issue(org, ref, qty=5)

    async def _check_wait() -> None:
        async with dbmod.SessionLocal() as db:
            t = await db.scalar(select(Todo).where(Todo.kind == "RECON_CONFIRM", Todo.ref_type == "docrecon"))
            assert t is not None and t.push_state == "WAIT"
            assert await wecom.push_pending(db) == {"sent": 0, "failed": 0}
            await db.commit()

    asyncio.run(_check_wait())
    assert wx_card.sent == []

    # 同在 22:00 提交普通领料申请：不受对账 WAIT 影响，照常即时发卡
    make_req(org, ref, who="a1")

    async def _push_normal() -> None:
        async with dbmod.SessionLocal() as db:
            assert await wecom.push_pending(db) == {"sent": 1, "failed": 0}
            await db.commit()

    asyncio.run(_push_normal())
    assert len(wx_card.sent) == 1 and wx_card.sent[0][0] == ["wx.lead_a"]
    wx_card.sent.clear()

    st = org.ok(org.get("admin", "/api/recon/card-push/settings"))
    assert st["pending_wait_count"] == 1 and st["in_window_now"] is False

    # 23:00 仍在时段外：quarter_hour 不发卡
    clock.set_now(datetime(2026, 11, 2, 23, 0, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert wx_card.sent == []

    # 周二 09:05 进入允许时段：quarter_hour 自动补发顺延卡片
    clock.set_now(datetime(2026, 11, 3, 9, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(wx_card.sent) == 1
    uids, title, desc, url, btntxt = wx_card.sent[0]
    assert uids == ["wx.keeper"]
    assert title.startswith("【对账预警】")
    assert ll1["no"] in desc
    assert url == "https://rmlm.example.com/recon?tab=docs"
    assert btntxt == "去处理"
    wx_card.sent.clear()

    # 2. 时段外顺延但入窗前已被确认且禁用了 resolve 场景：入窗后自动放弃
    clock.set_now(datetime(2026, 11, 3, 21, 0, 0))
    ll2 = partial_issue(org, ref, qty=3)
    rec2 = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ll2["no"])
    org.ok(org.post("keeper", f"/api/recon/docs/{rec2['id']}/confirm"))
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "realtime",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "outside_window_policy": "skip",
        "scenes": {"claim": True, "resolve": False, "escalate": False},
        "diff_kinds": ["QTY_MISMATCH"],  # 过滤掉 UNBOUND
    }))
    clock.set_now(datetime(2026, 11, 4, 10, 0, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert not [c for c in wx_card.sent if "/recon" in c[3]]
    wx_card.sent.clear()

    # 3. 异常类型过滤：只允许 QTY_MISMATCH，新产生 UNBOUND 不进入推送队列
    ll_skip = partial_issue(org, ref, qty=4)
    rec_skip = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ll_skip["no"])

    async def _check_skip() -> None:
        async with dbmod.SessionLocal() as db:
            t_skip = await db.scalar(select(Todo).where(Todo.ref_type == "docrecon", Todo.ref_id == rec_skip["id"]))
            assert t_skip is not None and t_skip.push_state is None
            await wecom.push_pending(db)
            await db.commit()

    asyncio.run(_check_skip())
    assert not [c for c in wx_card.sent if "/recon" in c[3]]
    wx_card.sent.clear()

    # 4. 非时段策略 = skip：20:00 产生的异常直接跳过，次日入窗也不补发
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "realtime",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "outside_window_policy": "skip",
        "scenes": {"claim": True, "resolve": True, "escalate": True},
        "diff_kinds": ["UNBOUND", "QTY_MISMATCH"],
    }))
    clock.set_now(datetime(2026, 11, 4, 20, 0, 0))
    partial_issue(org, ref, qty=6)
    clock.set_now(datetime(2026, 11, 5, 10, 0, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert not [c for c in wx_card.sent if "/recon" in c[3]]
    wx_card.sent.clear()

    # 5. 关闭对账开关后，企微客户端内确认对账触发 fallback/bind 也不会发出对账消息卡
    st_pol = org.ok(org.get("admin", "/api/wecom/card-policy"))
    pol_cfg = st_pol["policy"]
    pol_cfg["realtime_todos"]["auto_native_todo_popup"] = True
    org.ok(org.put("admin", "/api/wecom/card-policy", {"recon": st_pol["recon"]["config"], "policy": pol_cfg}))
    org.ok(org.put("admin", "/api/recon/card-push/settings", {"enabled": False}))
    ll3 = partial_issue(org, ref, qty=2)
    rec3 = next(d for d in org.ok(org.get("fin", "/api/recon/docs")) if d["erp_doc_no"] == ll3["no"])
    wx_h = {**org._h("keeper"), "User-Agent": "Mozilla/5.0 wxwork/5.0.9"}
    resp = org.c.post(f"/api/recon/docs/{rec3['id']}/confirm", headers=wx_h)
    org.ok(resp)
    hdr = resp.headers.get("X-WeCom-Todos", "")
    tids = [int(x) for x in hdr.split(",") if x.strip()]
    assert tids
    fb = org.ok(org.post("keeper", "/api/wecom/todos/fallback", {"todo_ids": tids}))
    assert fb["queued"] == 0
    bd = org.ok(org.post("keeper", "/api/wecom/todos/bind", {"todo_ids": tids, "wecom_todo_id": "wx-diff-1"}))
    assert bd["pushed"] == 0


def test_realtime_custom_recipients_cc_and_antispam_fold(org, ref, wx_card):
    """实时模式：自定义接收人 + 额外抄送，以及单批超出 realtime_max_per_run 时自动折叠成汇总卡防刷屏。"""
    _bind_wecom_users(ref, {"keeper": "wx.keeper", "fin": "wx.fin", "admin": "wx.admin", "vp": "wx.vp"})
    clock.set_now(datetime(2026, 11, 2, 10, 0, 0))

    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "realtime",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "scenes": {"claim": True, "resolve": True, "escalate": True},
        "diff_kinds": ["UNBOUND"],
        "recipient_mode": "custom",
        "claim_roles": [],
        "claim_user_ids": [ref.user("fin")],
        "resolve_roles": ["FINANCE"],
        "resolve_user_ids": [],
        "extra_user_ids": [ref.user("admin"), ref.user("vp")],
        "realtime_max_per_run": 3,
    }))

    for i in range(5):
        partial_issue(org, ref, qty=i + 1)

    async def _push_batch() -> dict:
        async with dbmod.SessionLocal() as db:
            r = await wecom.push_pending(db)
            await db.commit()
            return r

    res = asyncio.run(_push_batch())

    by_user: dict[str, list[str]] = {}
    for uids, title, _, _, _ in wx_card.sent:
        by_user.setdefault(uids[0], []).append(title)
    # 指定关账复核员、抄送有查看权限的管理员。无单据查看权限的审核人不收到卡片。
    assert set(by_user) == {"wx.fin", "wx.admin"}
    assert "wx.keeper" not in by_user and "wx.vp" not in by_user
    assert res["sent"] == 6 and res["failed"] == 0
    for titles in by_user.values():
        assert len(titles) == 3
        assert any("另有 3 条" in t for t in titles)


def test_digest_mode_schedule_preview_send_now_and_tick_order(org, ref, wx_card):
    """定时汇总模式：预览、按每日时间点/固定间隔触发、同槽位不重发、无变化跳过、工作日过滤、手动立即发送、tick 先对账后发汇总。"""
    _bind_wecom_users(ref, {"keeper": "wx.keeper", "fin": "wx.fin", "admin": "wx.admin"})

    # 1. 配置每日 09:00、14:00 定时汇总（周一~周五），最多列 2 条
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "digest",
        "weekdays": [1, 2, 3, 4, 5],
        "schedule_type": "daily_times",
        "daily_times": ["09:00", "14:00"],
        "skip_when_empty": True,
        "only_on_change": True,
        "scenes": {"claim": True, "resolve": True, "escalate": True},
        "diff_kinds": ["UNBOUND", "QTY_MISMATCH"],
        "recipient_mode": "default",
        "extra_user_ids": [ref.user("admin")],
        "title_prefix": "【日报】",
        "btn_text": "立即核对",
        "link_path": "/recon",
        "digest_max_items": 2,
    }))

    # 制造 3 张未绑定单据（归属 keeper），其中 1 张确认对账变为待关账复核
    clock.set_now(datetime(2026, 11, 2, 8, 30, 0))
    d1 = partial_issue(org, ref, qty=5)
    partial_issue(org, ref, qty=6)
    partial_issue(org, ref, qty=7)
    docs = org.ok(org.get("fin", "/api/recon/docs"))
    first = next(d for d in docs if d["erp_doc_no"] == d1["no"])
    org.ok(org.post("keeper", f"/api/recon/docs/{first['id']}/confirm"))

    async def _check_no_rt() -> None:
        async with dbmod.SessionLocal() as db:
            assert await wecom.push_pending(db) == {"sent": 0, "failed": 0}
            await db.commit()

    asyncio.run(_check_no_rt())
    assert wx_card.sent == []

    # 2. 预览效果：显式抄送 admin 仍合并成一张卡，纯管理员 admin2 在财务有人时不进默认名单。
    pv = org.ok(org.post("admin", "/api/recon/card-push/preview", {}))
    assert pv["matched_diffs"] == 3 and pv["claim_count"] == 2 and pv["resolve_count"] == 1
    assert pv["recipient_count"] == 3  # keeper, fin, admin
    assert all(u["username"] != "admin2" for u in pv["unlinked_recipients"])
    admin_msg = next(m for m in pv["messages"] if m["wecom_userid"] == "wx.admin")
    assert admin_msg["diff_count"] == 3 and "待对账异常 2 单 · 待关账复核 1 单" in admin_msg["description"]
    assert "另有 1 项" in admin_msg["description"]
    assert wx_card.sent == []

    # 3. 08:45 未到 09:00 槽位：不触发
    clock.set_now(datetime(2026, 11, 2, 8, 45, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert wx_card.sent == []

    # 4. 08:50 首次预览已过期，必须重新核对名单后确认手动发送。
    clock.set_now(datetime(2026, 11, 2, 8, 50, 0))
    send_url = "/api/recon/card-push/send-now"
    assert org.post("admin", send_url, {}).status_code == 409
    assert org.post("admin", send_url, {"confirm_manual": True, "confirm_token": pv["confirm_token"]}).status_code == 409
    assert wx_card.sent == []
    fresh = org.ok(org.post("admin", "/api/recon/card-push/preview", {}))
    now_res = org.ok(org.post("admin", send_url, {"confirm_manual": True, "confirm_token": fresh["confirm_token"]}))
    assert now_res["result"]["sent"] == 3 and now_res["result"]["manual"] is True
    assert len(wx_card.sent) == 3
    assert all(btn == "立即核对" and title.startswith("【日报】") for _, title, _, _, btn in wx_card.sent)
    wx_card.sent.clear()

    # 5. 手动发送不占用定时基线，09:05 到达 09:00 槽位后仍正常发给三人。
    clock.set_now(datetime(2026, 11, 2, 9, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert sorted(c[0][0] for c in wx_card.sent) == ["wx.admin", "wx.fin", "wx.keeper"]
    wx_card.sent.clear()

    # 新增待核对单据，09:20 同一槽位不重发。14:05 仅经手人与抄送人有变化。
    partial_issue(org, ref, qty=9)
    clock.set_now(datetime(2026, 11, 2, 9, 20, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert wx_card.sent == []

    clock.set_now(datetime(2026, 11, 2, 14, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert sorted(c[0][0] for c in wx_card.sent) == ["wx.admin", "wx.keeper"]
    wx_card.sent.clear()

    def recon_cards():
        return [c for c in wx_card.sent if "/recon" in c[3]]

    # 6. 周六 09:05（非工作日）：不发送
    clock.set_now(datetime(2026, 11, 7, 9, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert recon_cards() == []
    wx_card.sent.clear()

    # 7. 固定间隔模式（每 60 分钟，限定 09:00~18:00）
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "digest",
        "weekdays": [1, 2, 3, 4, 5],
        "schedule_type": "interval",
        "interval_minutes": 60,
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "only_on_change": False,
        "skip_when_empty": True,
        "scenes": {"claim": True, "resolve": False, "escalate": False},
        "diff_kinds": ["UNBOUND"],
    }))
    clock.set_now(datetime(2026, 11, 9, 8, 30, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert recon_cards() == []
    wx_card.sent.clear()

    clock.set_now(datetime(2026, 11, 9, 9, 10, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(recon_cards()) == 1 and recon_cards()[0][0] == ["wx.keeper"]
    wx_card.sent.clear()

    clock.set_now(datetime(2026, 11, 9, 9, 40, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert recon_cards() == []
    wx_card.sent.clear()

    clock.set_now(datetime(2026, 11, 9, 10, 10, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(recon_cards()) == 1
    wx_card.sent.clear()

    # 8. 全部单据关账后：skip_when_empty=False 发送"对账正常"卡片
    async def _close_all() -> None:
        async with dbmod.SessionLocal() as db:
            for r in (await db.scalars(select(DocRecon))).all():
                r.state = "CLOSED"
                r.issue_count = 0
            await db.commit()

    asyncio.run(_close_all())
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "digest",
        "weekdays": [1, 2, 3, 4, 5],
        "schedule_type": "daily_times",
        "daily_times": ["11:00"],
        "skip_when_empty": False,
        "only_on_change": False,
        "scenes": {"claim": True, "resolve": False, "escalate": False},
        "diff_kinds": ["UNBOUND"],
    }))
    clock.set_now(datetime(2026, 11, 10, 11, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(recon_cards()) == 1 and "对账正常" in recon_cards()[0][1]
    wx_card.sent.clear()

    # 9. 当天首次 tick 在汇总时间点触发时，先跑 daily(recon.run) 再跑 recon_card 汇总
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "digest",
        "weekdays": [1, 2, 3, 4, 5],
        "schedule_type": "daily_times",
        "daily_times": ["09:00"],
        "skip_when_empty": True,
        "only_on_change": False,
        "scenes": {"claim": True, "resolve": False, "escalate": False},
        "diff_kinds": ["UNBOUND"],
    }))

    req = make_req(org, ref, qty=12)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))

    async def _insert_doc() -> None:
        async with dbmod.SessionLocal() as db:
            from app.db.models import ErpDoc, ErpLine, Material
            from app.modules.erp.services.erp import bind

            mat = await db.scalar(select(Material).where(Material.code == "M-CABLE"))
            other = await db.scalar(select(Material).where(Material.code == "M-MPO"))
            doc = ErpDoc(no="QTCK-TICK-ORDER", doc_type="LL", doc_date=datetime(2026, 11, 11).date(),
                         erp_doc_status="C", erp_cancel_status="A")
            doc.lines.append(ErpLine(line_no=1, material_id=mat.id, qty=12))
            doc.lines.append(ErpLine(line_no=2, material_id=other.id, qty=1))
            db.add(doc)
            await db.flush()
            keeper = await db.scalar(select(User).where(User.username == "keeper"))
            await bind(db, keeper, req["items"][0]["id"], doc.lines[0].id, expected_qty=doc.lines[0].qty)
            await db.commit()

    asyncio.run(_insert_doc())

    clock.set_now(datetime(2026, 11, 11, 9, 5, 0))

    async def _run_tick() -> dict:
        async with dbmod.SessionLocal() as db:
            r = await jobs.tick(db)
            await db.commit()
            return r

    tk = asyncio.run(_run_tick())
    assert tk["daily"]["recon"]["created"] >= 1
    assert tk["quarter_hour"]["recon_card"]["digest"]["sent"] == 1
    assert any("QTCK-TICK-ORDER" in desc for _, _, desc, _, _ in recon_cards())

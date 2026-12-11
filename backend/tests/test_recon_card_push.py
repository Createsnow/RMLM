"""对账差异企微消息卡网页配置：默认关闭、权限边界、参数校验、实时时段顺延/跳过/折叠、定时汇总与手动测试。"""
import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.db.models import ReconDiff, Todo, User
from app.modules.ops.services import jobs
from app.platform import wecom

from .helpers import erp_doc, make_req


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
    """默认关闭对账差异消息卡：站内待办与其他业务（如领料审核）企微消息卡完全不受影响；仅管理员可修改配置。"""
    _bind_wecom_users(ref, {"keeper": "wx.keeper", "fin": "wx.fin", "admin": "wx.admin", "lead_a": "wx.lead_a"})

    # 权限校验：普通用户无权看/改；对账专员/财务只读状态；系统管理员可写/预览/立即发送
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

    # 制造对账差异并认领：站内 RECON_CLAIM / RECON_RESOLVE 待办照常生成，但默认关闭时不推送企微消息卡
    ll = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])
    org.ok(org.post("keeper", "/api/recon/run"))
    diff = next(d for d in org.ok(org.get("fin", "/api/recon/diffs")) if d["erp_doc_no"] == ll["no"])
    assert any(t["kind"] == "RECON_CLAIM" and t["ref_id"] == diff["id"] for t in org.ok(org.get("keeper", "/api/todos")))
    org.ok(org.post("keeper", f"/api/recon/diffs/{diff['id']}/claim"))
    assert any(t["kind"] == "RECON_RESOLVE" and t["ref_id"] == diff["id"] for t in org.ok(org.get("fin", "/api/todos")))

    async def _check_recon_disabled() -> None:
        async with dbmod.SessionLocal() as db:
            recon_todos = list((await db.scalars(select(Todo).where(Todo.ref_type == "diff"))).all())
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
    bad({"enabled": True, "recipient_mode": "custom", "claim_roles": [], "claim_user_ids": [], "extra_user_ids": []}, "待认领")
    bad({"extra_user_ids": [999999]}, "不存在")


def test_realtime_mode_window_defer_skip_filters_and_wecom_client(org, ref, wx_card):
    """实时模式：时段外顺延（WAIT）不阻塞普通待办、入窗自动补发、已平自动放弃、跳过策略、环节与差异类型过滤、企微内绑定/兜底同步受控。"""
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
        "diff_kinds": ["LL_UNBOUND", "LL_MISMATCH"],
        "recipient_mode": "default",
        "title_prefix": "【对账预警】",
        "btn_text": "去处理",
        "link_path": "/recon?tab=diffs",
    }))

    # 周一 22:00（允许时段外）产生差异：进入 WAIT，不立刻发卡
    clock.set_now(datetime(2026, 11, 2, 22, 0, 0))
    ll1 = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])
    async def _check_wait() -> None:
        async with dbmod.SessionLocal() as db:
            t = await db.scalar(select(Todo).where(Todo.kind == "RECON_CLAIM", Todo.ref_type == "diff"))
            assert t is not None and t.push_state == "WAIT"
            assert await wecom.push_pending(db) == {"sent": 0, "failed": 0}
            await db.commit()

    asyncio.run(_check_wait())
    assert wx_card.sent == []

    # 同在 22:00 提交普通领料申请：不受对账差异 WAIT 影响，照常即时发卡
    make_req(org, ref, who="a1")

    async def _push_normal() -> None:
        async with dbmod.SessionLocal() as db:
            assert await wecom.push_pending(db) == {"sent": 1, "failed": 0}
            await db.commit()

    asyncio.run(_push_normal())
    assert len(wx_card.sent) == 1 and wx_card.sent[0][0] == ["wx.lead_a"]
    wx_card.sent.clear()

    # 状态接口显示待顺延数量 = 1
    st = org.ok(org.get("admin", "/api/recon/card-push/settings"))
    assert st["pending_wait_count"] == 1 and st["in_window_now"] is False

    # 23:00 仍在时段外：quarter_hour 不发卡
    clock.set_now(datetime(2026, 11, 2, 23, 0, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert wx_card.sent == []

    # 周二 09:05 进入允许时段：quarter_hour 自动补发顺延卡片（带自定义前缀、按钮和路径）
    clock.set_now(datetime(2026, 11, 3, 9, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(wx_card.sent) == 1
    uids, title, desc, url, btntxt = wx_card.sent[0]
    assert uids == ["wx.keeper"]
    assert title.startswith("【对账预警】")
    assert ll1["no"] in desc
    assert url == "https://rmlm.example.com/recon?tab=diffs"
    assert btntxt == "去处理"
    wx_card.sent.clear()

    # 2. 时段外顺延但入窗前已被认领关闭：入窗后自动放弃，不发过期卡片
    clock.set_now(datetime(2026, 11, 3, 21, 0, 0))
    ll2 = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 3}])
    diff2 = next(d for d in org.ok(org.get("fin", "/api/recon/diffs")) if d["erp_doc_no"] == ll2["no"])
    org.ok(org.post("keeper", f"/api/recon/diffs/{diff2['id']}/claim"))  # 认领会关闭 RECON_CLAIM，生成 RECON_RESOLVE(WAIT)
    # 改为仅启用待认领、禁用待关闭，同时切回时段内
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "realtime",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "outside_window_policy": "skip",
        "scenes": {"claim": True, "resolve": False, "escalate": False},
        "diff_kinds": ["LL_MISMATCH"],  # 过滤掉 LL_UNBOUND
    }))
    clock.set_now(datetime(2026, 11, 4, 10, 0, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    # 其他业务提醒（如 4 小时未审催办）不受影响，但不能发出任何对账差异卡片
    assert not [c for c in wx_card.sent if "对账差异" in c[1] or "/recon" in c[3]]
    wx_card.sent.clear()

    # 3. 差异类型过滤：当前只允许 LL_MISMATCH，新产生 LL_UNBOUND 不进入推送队列也不发对账卡片
    ll_skip = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 4}])
    diff_skip = next(d for d in org.ok(org.get("fin", "/api/recon/diffs")) if d["erp_doc_no"] == ll_skip["no"])
    async def _check_skip() -> None:
        async with dbmod.SessionLocal() as db:
            t_skip = await db.scalar(select(Todo).where(Todo.ref_type == "diff", Todo.ref_id == diff_skip["id"]))
            assert t_skip is not None and t_skip.push_state is None
            await wecom.push_pending(db)
            await db.commit()

    asyncio.run(_check_skip())
    assert not [c for c in wx_card.sent if "对账差异" in c[1] or "/recon" in c[3]]
    wx_card.sent.clear()

    # 4. 非时段策略 = skip：20:00 产生的差异直接跳过，次日入窗也不补发
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "realtime",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "outside_window_policy": "skip",
        "scenes": {"claim": True, "resolve": True, "escalate": True},
        "diff_kinds": ["LL_UNBOUND", "LL_MISMATCH"],
    }))
    clock.set_now(datetime(2026, 11, 4, 20, 0, 0))
    erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 6}])
    clock.set_now(datetime(2026, 11, 5, 10, 0, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert not [c for c in wx_card.sent if "对账差异" in c[1] or "/recon" in c[3]]
    wx_card.sent.clear()

    # 5. 关闭对账开关后（即使开启了企微原生待办自动弹窗），企微客户端内认领差异触发 bind / fallback 也不会发出对账差异消息卡
    st_pol = org.ok(org.get("admin", "/api/wecom/card-policy"))
    pol_cfg = st_pol["policy"]
    pol_cfg["realtime_todos"]["auto_native_todo_popup"] = True
    org.ok(org.put("admin", "/api/wecom/card-policy", {"recon": st_pol["recon"]["config"], "policy": pol_cfg}))
    org.ok(org.put("admin", "/api/recon/card-push/settings", {"enabled": False}))
    ll3 = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 2}])
    diff3 = next(d for d in org.ok(org.get("fin", "/api/recon/diffs")) if d["erp_doc_no"] == ll3["no"])
    wx_h = {**org._h("keeper"), "User-Agent": "Mozilla/5.0 wxwork/5.0.9"}
    resp = org.c.post(f"/api/recon/diffs/{diff3['id']}/claim", headers=wx_h)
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
    _bind_wecom_users(ref, {"keeper": "wx.keeper", "fin": "wx.fin", "vp": "wx.vp"})
    clock.set_now(datetime(2026, 11, 2, 10, 0, 0))

    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "realtime",
        "weekdays": [1, 2, 3, 4, 5],
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "scenes": {"claim": True, "resolve": True, "escalate": True},
        "diff_kinds": ["LL_UNBOUND"],
        "recipient_mode": "custom",
        "claim_roles": [],
        "claim_user_ids": [ref.user("fin")],
        "resolve_roles": ["FINANCE"],
        "resolve_user_ids": [],
        "extra_user_ids": [ref.user("vp")],
        "realtime_max_per_run": 3,
    }))

    # 一次性制造 5 条差异（未调用 push_pending 前先攒在一批）
    for i in range(5):
        erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": i + 1}])

    async def _push_batch() -> dict:
        async with dbmod.SessionLocal() as db:
            r = await wecom.push_pending(db)
            await db.commit()
            return r

    res = asyncio.run(_push_batch())

    # 每位接收人（fin 和 vp）最多 3 张卡（前 2 张逐条 + 第 3 张折叠余下 3 条）；keeper 不在自定义名单内不发
    by_user: dict[str, list[str]] = {}
    for uids, title, _, _, _ in wx_card.sent:
        by_user.setdefault(uids[0], []).append(title)
    assert set(by_user) == {"wx.fin", "wx.vp"}
    assert "wx.keeper" not in by_user
    assert res["sent"] == 6 and res["failed"] == 0
    for titles in by_user.values():
        assert len(titles) == 3
        assert any("另有 3 条" in t for t in titles)


def test_digest_mode_schedule_preview_send_now_and_tick_order(org, ref, wx_card):
    """定时汇总模式：预览、按每日时间点/固定间隔触发、同槽位不重发、无变化跳过、工作日过滤、手动立即发送、tick 先对账后发汇总。"""
    _bind_wecom_users(ref, {"keeper": "wx.keeper", "fin": "wx.fin", "admin": "wx.admin"})
    # admin2 故意不绑企微，验证预览能提示 unlinked_recipients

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
        "diff_kinds": ["LL_UNBOUND", "LL_MISMATCH"],
        "recipient_mode": "default",
        "extra_user_ids": [ref.user("admin")],
        "title_prefix": "【日报】",
        "btn_text": "立即核对",
        "link_path": "/recon",
        "digest_max_items": 2,
    }))

    # 制造 3 条待认领差异，其中 1 条认领为待关闭
    clock.set_now(datetime(2026, 11, 2, 8, 30, 0))  # 周一 08:30
    d1 = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])
    erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 6}])
    erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 7}])
    diffs = org.ok(org.get("fin", "/api/recon/diffs"))
    first = next(d for d in diffs if d["erp_doc_no"] == d1["no"])
    org.ok(org.post("keeper", f"/api/recon/diffs/{first['id']}/claim"))

    # 定时汇总模式下，产生差异时不发实时卡片
    async def _check_no_rt() -> None:
        async with dbmod.SessionLocal() as db:
            assert await wecom.push_pending(db) == {"sent": 0, "failed": 0}
            await db.commit()

    asyncio.run(_check_no_rt())
    assert wx_card.sent == []

    # 2. 预览效果：不实际发卡，正确合并 admin（同时收到待认领 + 待关闭）为 1 张卡，并标出未绑企微的 admin2
    pv = org.ok(org.post("admin", "/api/recon/card-push/preview", {}))
    assert pv["matched_diffs"] == 3 and pv["claim_count"] == 2 and pv["resolve_count"] == 1
    assert pv["recipient_count"] == 3  # keeper, fin, admin
    assert any(u["username"] == "admin2" for u in pv["unlinked_recipients"])
    admin_msg = next(m for m in pv["messages"] if m["wecom_userid"] == "wx.admin")
    assert admin_msg["diff_count"] == 3 and "待认领 2 条 · 待关闭 1 条" in admin_msg["description"]
    assert "另有 1 条" in admin_msg["description"]  # digest_max_items=2 截断第 3 条
    assert wx_card.sent == []

    # 3. 08:45 未到 09:00 槽位：不触发
    clock.set_now(datetime(2026, 11, 2, 8, 45, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert wx_card.sent == []

    # 4. 08:50 管理员手动立即测试发送：立刻发出 3 张卡，且不占用 09:00 定时槽位
    clock.set_now(datetime(2026, 11, 2, 8, 50, 0))
    now_res = org.ok(org.post("admin", "/api/recon/card-push/send-now", {}))
    assert now_res["result"]["sent"] == 3 and now_res["result"]["manual"] is True
    assert len(wx_card.sent) == 3
    assert all(btn == "立即核对" and title.startswith("【日报】") for _, title, _, _, btn in wx_card.sent)
    wx_card.sent.clear()

    # 5. 09:05 到达 09:00 槽位：因为 only_on_change=True 且 08:50 刚发过相同指纹，自动跳过
    clock.set_now(datetime(2026, 11, 2, 9, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert wx_card.sent == []

    # 新增 1 条差异后，09:20 同一槽位 09:00 已处理不重发；到 14:05 槽位时检测到变化即自动发出！
    erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 9}])
    clock.set_now(datetime(2026, 11, 2, 9, 20, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert wx_card.sent == []

    clock.set_now(datetime(2026, 11, 2, 14, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(wx_card.sent) == 3
    wx_card.sent.clear()

    def recon_cards():
        return [c for c in wx_card.sent if "/recon" in c[3]]

    # 6. 周六 09:05（非工作日）：不发送对账汇总卡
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
        "diff_kinds": ["LL_UNBOUND"],
    }))
    # 周一 08:30 不在窗口内 → 不发对账汇总卡
    clock.set_now(datetime(2026, 11, 9, 8, 30, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert recon_cards() == []
    wx_card.sent.clear()
    # 周一 09:10 在窗口内且距上次已超 60 分钟 → 发给 keeper
    clock.set_now(datetime(2026, 11, 9, 9, 10, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(recon_cards()) == 1 and recon_cards()[0][0] == ["wx.keeper"]
    wx_card.sent.clear()
    # 09:40 未满 60 分钟 → 不发
    clock.set_now(datetime(2026, 11, 9, 9, 40, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert recon_cards() == []
    wx_card.sent.clear()
    # 10:10 满 60 分钟 → 再次发送
    clock.set_now(datetime(2026, 11, 9, 10, 10, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert len(recon_cards()) == 1
    wx_card.sent.clear()

    # 8. 无未平差异时：skip_when_empty=False 发送"对账正常"卡片
    async def _resolve_all() -> None:
        async with dbmod.SessionLocal() as db:
            for d in (await db.scalars(select(ReconDiff))).all():
                d.state = "RESOLVED"
                d.diff = 0
            await db.commit()

    asyncio.run(_resolve_all())
    org.ok(org.put("admin", "/api/recon/card-push/settings", {
        "enabled": True,
        "mode": "digest",
        "weekdays": [1, 2, 3, 4, 5],
        "schedule_type": "daily_times",
        "daily_times": ["11:00"],
        "skip_when_empty": False,
        "only_on_change": False,
        "scenes": {"claim": True, "resolve": False, "escalate": False},
        "diff_kinds": ["LL_UNBOUND"],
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
        "diff_kinds": ["LL_UNBOUND"],
    }))
    # 直接插入一张未跑过 recon.run 的 ERP 单据，模拟当天首次 tick 在 09:05 运行
    async def _insert_doc() -> None:
        async with dbmod.SessionLocal() as db:
            from app.db.models import ErpDoc, ErpLine, Material

            mat = await db.scalar(select(Material).where(Material.code == "M-CABLE"))
            doc = ErpDoc(no="QTCK-TICK-ORDER", doc_type="LL", doc_date=datetime(2026, 11, 11).date(),
                         erp_doc_status="C", erp_cancel_status="A")
            doc.lines.append(ErpLine(line_no=1, material_id=mat.id, qty=12))
            db.add(doc)
            await db.commit()

    asyncio.run(_insert_doc())

    clock.set_now(datetime(2026, 11, 11, 9, 5, 0))

    async def _run_tick() -> dict:
        async with dbmod.SessionLocal() as db:
            r = await jobs.tick(db)
            await db.commit()
            return r

    tk = asyncio.run(_run_tick())
    assert tk["daily"]["recon"]["opened"] >= 1
    assert tk["quarter_hour"]["recon_card"]["digest"]["sent"] == 1
    assert any("QTCK-TICK-ORDER" in desc for _, _, desc, _, _ in recon_cards())

"""企业微信消息卡统一推送总控台测试：ERP 异常默认止血、历史积压清理、汇总与折叠、实时待办/通知细粒度开关、运维告警防刷屏。"""
import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app import db as dbmod
from app.core.config import settings
from app.db.models import ErpDoc, ErpLine, Material, Todo, User
from app.modules.ops.services import jobs
from app.platform import wecom
from app.platform.common import add_todo, notify

from .helpers import erp_doc, make_req


class FakePolicyWeCom:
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
def wx_pol(monkeypatch):
    monkeypatch.setattr(settings, "wecom_corp_id", "ww-test")
    monkeypatch.setattr(settings, "wecom_agent_id", "1000002")
    monkeypatch.setattr(settings, "wecom_secret", "s")
    monkeypatch.setattr(settings, "public_url", "https://rmlm.example.com")
    fake = FakePolicyWeCom()
    monkeypatch.setattr(wecom, "make_client", lambda: fake)
    return fake


def _bind_wx(ref, mapping: dict[str, str]) -> None:
    user_ids = {ref.user(uname): wx_uid for uname, wx_uid in mapping.items()}

    async def _run() -> None:
        async with dbmod.SessionLocal() as db:
            for uid, wx_uid in user_ids.items():
                (await db.get(User, uid)).wecom_userid = wx_uid
            await db.commit()

    asyncio.run(_run())


def test_default_stops_erp_unbound_unposted_and_clears_backlog(org, ref, wx_pol):
    """默认配置：ERP_UNBOUND / ERP_UNPOSTED / CLOSE_REMIND 及其 48h/72h 升级均不发企微卡；历史积压可查询并自动/手动清理；普通业务照常发送。"""
    _bind_wx(ref, {"keeper": "wx.keeper", "head": "wx.head", "vp": "wx.vp", "fin": "wx.fin", "lead_a": "wx.lead_a", "admin": "wx.admin"})

    # 权限边界：只有系统管理员可读写统一总控接口
    assert org.get("keeper", "/api/wecom/card-policy").status_code == 403
    assert org.put("fin", "/api/wecom/card-policy", {}).status_code == 403
    assert org.post("keeper", "/api/wecom/card-policy/clear-queue").status_code == 403

    # 1. 制造一张已过账但 24 小时后仍未绑定的金蝶领料单，触发 _unbound 生成 ERP_UNBOUND
    clock.set_now(datetime(2026, 11, 2, 9, 0, 0))
    ll = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 5}])
    clock.set_now(datetime(2026, 11, 3, 10, 0, 0))  # +25h

    async def _step1() -> None:
        async with dbmod.SessionLocal() as db:
            await jobs.quarter_hour(db)
            await db.commit()
            erp_todos = list((await db.scalars(select(Todo).where(Todo.kind == "ERP_UNBOUND"))).all())
            assert len(erp_todos) == 1
            # 站内待办照常生成，但企微消息卡默认关闭，不进入推送队列
            assert erp_todos[0].push_state is None
            assert await wecom.push_pending(db) == {"sent": 0, "failed": 0}
            await db.commit()

    asyncio.run(_step1())
    assert wx_pol.sent == []

    # 2. 48h 二级升级与 72h 三级挂账同样归属 erp_alerts，默认不发企微卡
    clock.set_now(datetime(2026, 11, 6, 12, 0, 0))  # +74h

    async def _step2() -> None:
        async with dbmod.SessionLocal() as db:
            await jobs.quarter_hour(db)
            await db.commit()
            esc_l2 = list((await db.scalars(select(Todo).where(Todo.kind == "ERP_UNBOUND", Todo.level == 2))).all())
            esc_l3 = list((await db.scalars(select(Todo).where(Todo.ref_type == "erpline", Todo.is_notice.is_(True)))).all())
            assert esc_l2 and esc_l3
            assert all(t.push_state is None for t in esc_l2 + esc_l3)

    asyncio.run(_step2())
    assert wx_pol.sent == []

    # 3. ERP_UNPOSTED 与 CLOSE_REMIND 同样默认不发企微卡
    keeper_id, fin_id = ref.user("keeper"), ref.user("fin")

    async def _step3() -> None:
        async with dbmod.SessionLocal() as db:
            t_unp = await add_todo(db, keeper_id, "ERP_UNPOSTED", f"金蝶单据 {ll['no']} 已反审核或作废", "erpdoc", 1)
            t_cls = await add_todo(db, fin_id, "CLOSE_REMIND", "请在 3 日前完成 2026-10 中台关账", "period", 202610)
            assert t_unp.push_state is None and t_cls.push_state is None
            await db.commit()

    asyncio.run(_step3())

    # 4. 模拟升级前历史库里残留的 PENDING ERP_UNBOUND 记录：总控接口可见 suppressed_count，一键清理后归零且不发企微
    async def _step4() -> None:
        async with dbmod.SessionLocal() as db:
            for t in (await db.scalars(select(Todo).where(Todo.kind.in_(("ERP_UNBOUND", "ERP_UNPOSTED"))))).all():
                t.push_state = "PENDING"
            await db.commit()

    asyncio.run(_step4())

    st = org.ok(org.get("admin", "/api/wecom/card-policy"))
    assert st["queue_summary"]["suppressed_count"] >= 3

    clr = org.ok(org.post("admin", "/api/wecom/card-policy/clear-queue"))
    assert clr["cleanup"]["cleared"] >= 3
    assert clr["status"]["queue_summary"]["suppressed_count"] == 0
    assert wx_pol.sent == []

    # 5. 普通实时业务待办（领料审核 APPROVE）不受影响，照常即时发送
    make_req(org, ref, who="a1")

    async def _step5() -> None:
        async with dbmod.SessionLocal() as db:
            res = await wecom.push_pending(db)
            assert res["sent"] >= 1 and res["failed"] == 0
            await db.commit()

    asyncio.run(_step5())
    assert any(c[0] == ["wx.lead_a"] for c in wx_pol.sent)


def test_erp_alerts_digest_preview_send_now_and_realtime_fold(org, ref, wx_pol):
    """ERP 单据异常通道：开启定时汇总按时间点合并每人 1 张卡、预览、手动立即发送、实时模式单批折叠防刷屏。"""
    _bind_wx(ref, {"keeper": "wx.keeper", "vp": "wx.vp", "fin": "wx.fin"})
    clock.set_now(datetime(2026, 11, 2, 8, 30, 0))  # 周一 08:30

    keeper_id, fin_id = ref.user("keeper"), ref.user("fin")

    async def _seed_erp_alerts() -> None:
        async with dbmod.SessionLocal() as db:
            for i in range(1, 5):
                await add_todo(db, keeper_id, "ERP_UNBOUND", f"ERP 有单无明细：QTCK-{i} 第 1 行，请补登", "erpline", 100 + i)
            await add_todo(db, keeper_id, "ERP_UNPOSTED", "金蝶单据 QTCK-9 已反审核或作废", "erpdoc", 200)
            await add_todo(db, fin_id, "CLOSE_REMIND", "请在 3 日前完成 2026-10 中台关账", "period", 202610)
            await db.commit()

    asyncio.run(_seed_erp_alerts())

    # 1. 开启 ERP 异常定时汇总（每日 09:00，额外抄送 vp，only_on_change=True）
    st = org.ok(org.get("admin", "/api/wecom/card-policy"))
    pol = st["policy"]
    pol["erp_alerts"].update({
        "enabled": True,
        "mode": "digest",
        "weekdays": [1, 2, 3, 4, 5],
        "schedule_type": "daily_times",
        "daily_times": ["09:00"],
        "only_on_change": True,
        "extra_user_ids": [ref.user("vp")],
        "digest_max_items": 2,
        "title_prefix": "【ERP预警】",
        "btn_text": "去补登",
        "link_path": "/erp",
    })
    org.ok(org.put("admin", "/api/wecom/card-policy", {"recon": st["recon"]["config"], "policy": pol}))

    # 2. 预览：不发企微。纯审核岗 vp 没有 ERP 查看及关账权限，个人抄送不能绕过业务权限。
    pv = org.ok(org.post("admin", "/api/wecom/card-policy/preview", {"channel": "erp_alerts", "config": pol["erp_alerts"]}))
    assert pv["matched_items"] == 6 and pv["recipient_count"] == 2
    assert {m["wecom_userid"] for m in pv["messages"]} == {"wx.keeper", "wx.fin"}
    keeper_msg = next(m for m in pv["messages"] if m["wecom_userid"] == "wx.keeper")
    assert keeper_msg["item_count"] == 5 and "另有 3 条" in keeper_msg["description"]
    assert wx_pol.sent == []

    # 3. 到达 09:05 定时巡检，仅两名有权人员收到汇总卡。
    clock.set_now(datetime(2026, 11, 2, 9, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    erp_cards = [c for c in wx_pol.sent if c[1].startswith("【ERP预警】")]
    assert len(erp_cards) == 2 and all(c[0] != ["wx.vp"] for c in erp_cards)
    assert all(c[3] == "https://rmlm.example.com/erp" and c[4] == "去补登" for c in erp_cards)
    wx_pol.sent.clear()

    # 4. 同一槽位 09:20 不重发
    clock.set_now(datetime(2026, 11, 2, 9, 20, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    assert not [c for c in wx_pol.sent if c[1].startswith("【ERP预警】")]

    # 5. 切为实时模式 + 单批上限 2 张：一次性新增 4 条 ERP_UNBOUND → keeper 只收 2 张（1 条单卡 + 1 张折叠 3 条卡）
    pol["erp_alerts"].update({
        "mode": "realtime",
        "window_enabled": True,
        "window_start": "09:00",
        "window_end": "18:00",
        "extra_user_ids": [],
        "realtime_max_per_run": 2,
    })
    org.ok(org.put("admin", "/api/wecom/card-policy", {"recon": st["recon"]["config"], "policy": pol}))

    clock.set_now(datetime(2026, 11, 2, 10, 0, 0))

    async def _batch_rt() -> dict:
        async with dbmod.SessionLocal() as db:
            for i in range(1, 5):
                await add_todo(db, keeper_id, "ERP_UNBOUND", f"ERP 有单无明细：BATCH-{i} 第 1 行，请补登", "erpline", 300 + i)
            await db.commit()
        async with dbmod.SessionLocal() as db:
            r = await wecom.push_pending(db)
            await db.commit()
            return r

    res = asyncio.run(_batch_rt())
    assert res == {"sent": 2, "failed": 0}
    titles = [c[1] for c in wx_pol.sent if c[0] == ["wx.keeper"]]
    assert len(titles) == 2 and any("另有 3 条" in t for t in titles)


def test_ledger_alerts_default_daily_digest(org, ref, wx_pol):
    """台账周期预警：默认工作日 09:00 定时汇总，产生多条超期/结项/季度确认时不发零散实时卡，到点每人合并 1 张汇总卡。"""
    _bind_wx(ref, {"a1": "wx.a1", "lead_a": "wx.lead_a"})
    clock.set_now(datetime(2026, 11, 2, 8, 30, 0))  # 周一 08:30

    a1_id, lead_a_id = ref.user("a1"), ref.user("lead_a")

    async def _seed_ledger_alerts() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_id)).frozen = True
            await add_todo(db, a1_id, "OVERDUE", "RM000001 已超过预计归还日，请退库、报废或申请改归还日", "line", 1)
            await add_todo(db, a1_id, "PROJECT_CLOSED", "项目 PDJ999 已结项，RM000002 须清零", "line", 2)
            await add_todo(db, a1_id, "QCONFIRM", "长周期物料季度在用确认：RM000003", "line", 3)
            await add_todo(db, lead_a_id, "UNFREEZE", "组员甲一 已被冻结新领用，请处理后解冻", "user", a1_id)
            await db.commit()
            assert await wecom.push_pending(db) == {"sent": 0, "failed": 0}
            await db.commit()

    asyncio.run(_seed_ledger_alerts())
    assert wx_pol.sent == []

    # 到达默认 09:00 汇总时间 → a1 收到 1 张包含 3 条预警的卡，lead_a 收到 1 张待解冻卡
    clock.set_now(datetime(2026, 11, 2, 9, 5, 0))
    org.ok(org.post("admin", "/api/admin/jobs/quarter_hour"))
    ledger_cards = [c for c in wx_pol.sent if c[1].startswith("【台账预警】")]
    assert len(ledger_cards) == 2
    a1_card = next(c for c in ledger_cards if c[0] == ["wx.a1"])
    assert "共 3 条" in a1_card[1]
    assert "超期" in a1_card[2] and "结项" in a1_card[2]


def test_realtime_todo_notice_switches_and_ops_folding(org, ref, wx_pol):
    """实时待办开关、原生待办后是否补发直达卡、低打扰通知静音开关、系统运维告警独立开关与折叠防刷屏。"""
    _bind_wx(ref, {"a1": "wx.a1", "lead_a": "wx.lead_a", "keeper": "wx.keeper", "admin": "wx.admin"})

    st = org.ok(org.get("admin", "/api/wecom/card-policy"))
    pol = st["policy"]
    # 1. 开启原生待办自动弹窗并关闭「原生待办后补发直达卡片」、关闭 ISSUE 卡片、静音所有低打扰通知、设置运维告警单批上限 3
    pol["realtime_todos"]["auto_native_todo_popup"] = True
    pol["realtime_todos"]["send_card_after_native_todo"] = False
    pol["realtime_todos"]["kinds"]["ISSUE"] = False
    pol["instant_notices"]["subtypes"]["PROXY_ACTION"] = False
    pol["instant_notices"]["subtypes"]["TRANSFER_ACCEPTED"] = False
    pol["instant_notices"]["subtypes"]["QCONFIRM_DONE"] = False
    pol["ops_alerts"]["max_per_run"] = 3
    org.ok(org.put("admin", "/api/wecom/card-policy", {"recon": st["recon"]["config"], "policy": pol}))

    # 企微客户端提交申请 → bind 绑定原生待办时不补发直达卡片（pushed=0），但 fallback 兜底仍正常发卡
    wx_h = {**org._h("a1"), "User-Agent": "Mozilla/5.0 wxwork/5.0.9"}
    r = org.c.post("/api/requisitions", headers=wx_h, json={
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "测试",
        "expected_return": "2026-11-30", "items": [{"material_id": ref.material("M-CABLE"), "qty": 2}],
    })
    req = org.ok(r)
    tids = [int(x) for x in r.headers.get("X-WeCom-Todos", "").split(",") if x.strip()]
    assert tids
    bd = org.ok(org.post("a1", "/api/wecom/todos/bind", {"todo_ids": tids, "wecom_todo_id": "wx-native-1"}))
    assert bd["bound"] == len(tids) and bd["pushed"] == 0

    # 普通浏览器审核通过：REQ_DECIDE（重要通知）发给 a1，但 ISSUE（已关闭）不发给 keeper
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    a1_id, admin_id = ref.user("a1"), ref.user("admin")

    async def _push_notices() -> None:
        async with dbmod.SessionLocal() as db:
            # 同时写入 1 条低打扰通知（代登记）和 1 条重要通知（退单）
            await notify(db, a1_id, "管理员 代您登记了「耗用」：RM000001", "line", 1)
            await notify(db, a1_id, "领料申请 REQ-999 已被领料专员退单（缺料），请修改后重提", "req", req["id"])
            await db.commit()
        async with dbmod.SessionLocal() as db:
            await wecom.push_pending(db)
            await db.commit()

    asyncio.run(_push_notices())

    sent_titles = [(u[0], title) for u, title, _, _, _ in wx_pol.sent]
    assert any(u == "wx.a1" and "已通过" in t for u, t in sent_titles)
    assert any(u == "wx.a1" and "退单" in t for u, t in sent_titles)
    assert not any("代您登记" in t for _, t in sent_titles)
    assert not any(u == "wx.keeper" and "待开单" in t for u, t in sent_titles)
    wx_pol.sent.clear()

    # 2. 系统运维告警：单批产生 6 条 SYNC_FAIL/JOB_FAIL，上限 3 → admin 只收 3 张（2 条单卡 + 1 张折叠 4 条卡）
    async def _push_ops() -> dict:
        async with dbmod.SessionLocal() as db:
            for i in range(1, 7):
                await add_todo(db, admin_id, "SYNC_FAIL", f"金蝶同步失败 #{i}", "job", i)
            await db.commit()
        async with dbmod.SessionLocal() as db:
            r = await wecom.push_pending(db)
            await db.commit()
            return r

    res = asyncio.run(_push_ops())
    assert res == {"sent": 3, "failed": 0}
    admin_titles = [c[1] for c in wx_pol.sent if c[0] == ["wx.admin"]]
    assert len(admin_titles) == 3
    assert all(t.startswith("【系统告警】") for t in admin_titles)
    assert any("另有 4 条" in t for t in admin_titles)


def test_policy_validation_rejects_invalid_inputs(org):
    """总控策略参数校验：非法时间、空事件列表、非法路径与不存在的抄送人 ID 应返回 400 中文提示。"""
    st = org.ok(org.get("admin", "/api/wecom/card-policy"))

    def bad(mutator, keyword):
        import copy

        pol = copy.deepcopy(st["policy"])
        mutator(pol)
        r = org.put("admin", "/api/wecom/card-policy", {"recon": st["recon"]["config"], "policy": pol})
        assert r.status_code == 400 and keyword in r.json()["detail"], (r.status_code, r.text)

    bad(lambda p: p["erp_alerts"].update({"enabled": True, "kinds": []}), "事件类型")
    bad(lambda p: p["erp_alerts"].update({"daily_times": ["9:0"]}), "时间点格式")
    bad(lambda p: p["ledger_alerts"].update({"link_path": "http://bad.com"}), "跳转路径")
    bad(lambda p: p["ops_alerts"].update({"max_per_run": 0}), "单批上限")
    bad(lambda p: p["erp_alerts"].update({"extra_user_ids": [999999]}), "不存在")

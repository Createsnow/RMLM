"""仅使用内存库和模拟企微客户端，覆盖真实升级任务、出队和重试。"""
from datetime import datetime, timedelta
from functools import partial
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.config import settings
from app.db import Base
from app.db.models import DocRecon, SysSetting, Todo, User
from app.modules.ops.services import jobs
from app.platform.wecom import escalation, policy, push, recon_card
from app.platform.wecom.constants import MAX_TRIES, WeComError


class TestEscalationCards(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all,
                                tables=[User.__table__, Todo.__table__, SysSetting.__table__, DocRecon.__table__])
        self.db = AsyncSession(engine, expire_on_commit=False, autoflush=False)
        self.addAsyncCleanup(self.db.close)
        self.client = AsyncMock()
        self.now = datetime(2026, 3, 3, 9)
        self.enterContext(patch.object(clock, "now", side_effect=lambda: self.now))
        self.enterContext(patch.multiple(settings, wecom_corp_id="test", wecom_agent_id=1, wecom_secret="test"))
        for uid, role in enumerate(("KEEPER", "KEEPER", "KEEPER", "APPROVER", "APPROVER", "ADMIN"), 1):
            self.db.add(User(id=uid, username=f"user{uid}", name=f"人员{uid}", roles=role, password_hash="-",
                             manager_id=4 if uid <= 3 else None, wecom_userid=f"wx{uid}"))
        await self.db.flush()

    async def _issue(self, ref_id=18):
        rows = [Todo(user_id=uid, kind="ISSUE", ref_type="req", ref_id=ref_id,
                     title=f"待开单：领料申请 REQ-{ref_id}", created_at=self.now - timedelta(hours=48))
                for uid in (1, 2, 3)]
        self.db.add_all(rows)
        await self.db.flush()
        return rows

    async def _send(self, ids=None):
        return await push.push_pending(self.db, ids=ids, client=self.client)

    async def test_one_card_per_recipient_at_each_stage(self):
        parents = await self._issue()
        assert await jobs._escalate_todos(self.db) == {"todo_l2": 3, "todo_l3": 0}
        assert await self._send(self.db.info.pop("wecom_push")) == {"sent": 1, "failed": 0}
        targets, title, desc, link = self.client.send_card.call_args.args
        assert targets == ["wx4"] and title == "【二级】待开单：领料申请 REQ-18"
        assert "合并 3 条" in desc and all(f"#{t.id}" in desc for t in parents)
        assert link.endswith("/m/todos")
        self.now += timedelta(days=1)
        assert await jobs._escalate_todos(self.db) == {"todo_l2": 0, "todo_l3": 3}
        assert await self._send() == {"sent": 2, "failed": 0}
        third = self.client.send_card.call_args_list[1:]
        assert sorted(call.args[0] for call in third) == [["wx4"], ["wx5"]]
        assert all("三级挂账" in call.args[1] and "合并 3 条" in call.args[2] for call in third)
        children = list(await self.db.scalars(select(Todo).where(Todo.parent_id.is_not(None))))
        assert len(children) == 9 and all(t.is_notice for t in children)
        assert sum(t.level == 2 and t.kind == "ISSUE" for t in children) == 3
        assert all(t.state == "OPEN" and t.push_state == "SENT" for t in children)
        assert all(sum(t.parent_id == p.id for t in children) == 3 for p in parents)
        assert await self._send() == {"sent": 0, "failed": 0}

    async def test_batch_boundary_failure_and_retry_do_not_split_the_group(self):
        await self._issue()
        await self._issue(19)
        await jobs._escalate_todos(self.db)
        self.client.send_card.side_effect = WeComError("模拟超时")
        with patch.object(push, "_PUSH_BATCH_SIZE", 1):
            with self.assertLogs("rmlm.wecom", level="WARNING"):
                assert await self._send() == {"sent": 0, "failed": 1}
            first = self.client.send_card.call_args
            rows = list(await self.db.scalars(select(Todo).where(Todo.level == 2)))
            assert len(rows) == 6 and all(t.push_state == "PENDING" for t in rows)
            assert sorted(t.push_tries for t in rows) == [0, 0, 0, 1, 1, 1]
            await self.db.commit()
            self.db.expunge_all()
            self.now += timedelta(minutes=15)
            self.client.send_card.side_effect = None
            assert await self._send() == {"sent": 1, "failed": 0}
            assert self.client.send_card.call_args == first
            assert await self._send() == {"sent": 1, "failed": 0}
            assert self.client.send_card.call_args.args[1] != first.args[1]
            assert self.client.send_card.call_args.args[3] == first.args[3]

    async def test_retry_limit_is_recorded_on_every_member(self):
        await self._issue()
        await jobs._escalate_todos(self.db)
        self.client.send_card.side_effect = WeComError("模拟超时")
        with self.assertLogs("rmlm.wecom", level="WARNING"):
            for _ in range(MAX_TRIES):
                assert await self._send() == {"sent": 0, "failed": 1}
        rows = list(await self.db.scalars(select(Todo).where(Todo.level == 2)))
        assert len(rows) == 3 and all(t.push_state == "FAIL" and t.push_tries == MAX_TRIES for t in rows)
        assert await self._send() == {"sent": 0, "failed": 0}

    async def test_full_page_finishes_started_groups_only(self):
        # 前 500 条包含 499 个不同单据和第 500 个单据的第一条，其他单据应留待下批。
        await self.db.execute(insert(Todo), [
            dict(user_id=4, ref_type="req", ref_id=ref, kind="ISSUE", level=2, parent_id=idx,
                 title=f"【二级】人员{idx}：待开单：REQ-{ref}", created_at=self.now, push_state="PENDING")
            for idx, ref in enumerate([*range(1, 501), 501, 500, 500], start=1)
        ])
        assert await self._send() == {"sent": 500, "failed": 0}
        assert "合并 3 条" in self.client.send_card.call_args.args[2]
        remaining = list(await self.db.scalars(select(Todo.ref_id).where(Todo.push_state == "PENDING")))
        assert remaining == [501]

    async def test_page_boundary_does_not_pull_in_unrelated_recipients(self):
        await self._issue()
        (await self.db.get(User, 2)).manager_id = 5
        await self.db.flush()
        await jobs._escalate_todos(self.db)
        with patch.object(push, "_PUSH_BATCH_SIZE", 1):
            assert await self._send() == {"sent": 1, "failed": 0}
            assert "涉及 2 位责任人" in self.client.send_card.call_args.args[2]
            assert await self._send() == {"sent": 1, "failed": 0}
            assert self.client.send_card.call_args.args[0] == ["wx5"]

    async def test_reopened_rounds_and_first_assignments_are_separate(self):
        parents = await self._issue()
        self.now += timedelta(days=1)
        await jobs._escalate_todos(self.db)
        for t in parents:
            t.state = "DONE"
        self.now += timedelta(days=4)
        await self._issue()
        self.now += timedelta(days=1)
        await jobs._escalate_todos(self.db)
        # 两个批次，同单、同级别、同接收人仍然分开发送。
        assert await self._send() == {"sent": 6, "failed": 0}
        for _ in range(2):
            self.db.add(Todo(kind="ISSUE", title="待开单：领料申请 REQ-18", ref_type="req", ref_id=18,
                             user_id=1, push_state="PENDING"))
        await self.db.flush()
        assert await self._send() == {"sent": 2, "failed": 0}

    async def test_recipient_checks_precede_merging(self):
        await self._issue()
        self.now += timedelta(days=1)
        await jobs._escalate_todos(self.db)
        (await self.db.get(User, 4)).active = False
        (await self.db.get(User, 5)).wecom_userid = None
        await self.db.flush()
        assert await self._send() == {"sent": 0, "failed": 0}
        assert not self.client.send_card.called

    async def test_disabled_escalation_suppresses_preexisting_queue(self):
        await self._issue()
        self.now += timedelta(days=1)
        await jobs._escalate_todos(self.db)
        await policy.save_policy(self.db, 6, {"realtime_todos": {"escalate_enabled": False}})
        assert await self._send() == {"sent": 0, "failed": 0}
        assert all(t.push_state is None and t.state == "OPEN" for t in await self.db.scalars(select(Todo)))
        assert not self.client.send_card.called

    async def test_managed_channels_merge_per_recipient_and_stage(self):
        await policy.save_policy(self.db, 6, {
            "erp_alerts": {"enabled": True, "mode": "realtime"},
            "ledger_alerts": {"enabled": True, "mode": "realtime"},
        })
        for kind, ref, rid, title in [
            ("ERP_UNBOUND", "erpline", 18, "出库单未绑定"),
            ("OVERDUE", "line", 18, "RM01 已超过预计归还日"),
            ("SYNC_FAIL", "job", 0, "后台同步失败"),
        ]:
            self.db.add_all(Todo(user_id=uid, kind=kind, ref_type=ref, ref_id=rid, title=title,
                                 created_at=self.now - timedelta(days=3)) for uid in (1, 2, 3))
        await self.db.flush()
        assert await jobs._escalate_todos(self.db) == {"todo_l2": 9, "todo_l3": 9}
        assert await self._send() == {"sent": 9, "failed": 0}
        calls = self.client.send_card.call_args_list
        for prefix in ("【台账预警】", "【ERP异常】", "【系统告警】"):
            cards = [c.args for c in calls if c.args[1].startswith(prefix)]
            assert sorted(c[0] for c in cards) == [["wx4"], ["wx4"], ["wx5"]]
            assert sum("【二级】" in c[1] for c in cards) == 1
            assert all("合并 3 条" in c[2] and "涉及 3 位责任人" in c[2] for c in cards)

    async def test_retry_only_the_failed_copy_of_merged_upgrades(self):
        await policy.save_policy(self.db, 6, {
            "erp_alerts": {"enabled": True, "mode": "realtime", "extra_user_ids": [6], "realtime_max_per_run": 1},
        })
        self.db.add_all(Todo(user_id=uid, kind="ERP_UNBOUND", ref_type="erpline", ref_id=rid, title="出库单未绑定",
                             created_at=self.now - timedelta(hours=48)) for uid in (1, 2, 3) for rid in (18, 19))
        await self.db.flush()
        await jobs._escalate_todos(self.db)

        async def fail_copy(users, *args, **kwargs):
            if users == ["wx6"]:
                raise WeComError("抄送暂时失败")

        self.client.send_card.side_effect = fail_copy
        assert await self._send() == {"sent": 1, "failed": 1}
        await self.db.commit()
        self.db.expunge_all()
        self.client.reset_mock(side_effect=True)
        assert await self._send() == {"sent": 1, "failed": 0}
        assert self.client.send_card.call_args.args[0] == ["wx6"]
        assert not list(await self.db.scalars(select(SysSetting).where(SysSetting.key.like("wecom:card:partial:%"))))
        assert all(t.push_state == "SENT" for t in await self.db.scalars(select(Todo).where(Todo.level == 2)))

    async def test_managed_copies_span_pages_without_disclosing_other_managers_groups(self):
        await policy.save_policy(self.db, 6, {
            "erp_alerts": {"enabled": True, "mode": "realtime", "extra_user_ids": [5, 6]},
        })
        (await self.db.get(User, 3)).manager_id = 5
        self.db.add_all(Todo(user_id=uid, kind="ERP_UNBOUND", ref_type="erpline", ref_id=18, title="出库单未绑定",
                             created_at=self.now - timedelta(hours=48)) for uid in (1, 2, 3))
        await self.db.flush()
        await jobs._escalate_todos(self.db)
        with patch.object(push, "_PUSH_BATCH_SIZE", 1):
            assert await self._send() == {"sent": 3, "failed": 0}
            assert await self._send() == {"sent": 0, "failed": 0}
        cards = {c.args[0][0]: c.args[2] for c in self.client.send_card.call_args_list}
        assert "涉及 2 位责任人" in cards["wx4"] and "#3" not in cards["wx4"]
        # wx5 仅为第三位责任人的上级，缺少 ERP 查看权限，不能通过指定抄送读到其他两人的升级。
        assert "合并" not in cards["wx5"] and "#1" not in cards["wx5"] and "#2" not in cards["wx5"]
        assert "涉及 3 位责任人" in cards["wx6"]
        # 三级产生 6 条通知（3 个来源 × 2 位审批人），每位抄送人也只能看到 3 个不同来源。
        self.now += timedelta(hours=24)
        await jobs._escalate_todos(self.db)
        assert await self._send() == {"sent": 3, "failed": 0}
        assert all("合并 3 条" in c.args[2] for c in self.client.send_card.call_args_list[3:])

    async def test_managed_deferred_copies_span_pages(self):
        await policy.save_policy(self.db, 6, {
            "ledger_alerts": {"enabled": True, "mode": "realtime", "extra_user_ids": [6], "window_start": "10:00"},
        })
        (await self.db.get(User, 2)).manager_id = 5
        self.db.add_all(Todo(user_id=uid, kind="OVERDUE", ref_type="line", ref_id=18, title="RM01 已超过预计归还日",
                             created_at=self.now - timedelta(hours=48)) for uid in (1, 2, 3))
        await self.db.flush()
        await jobs._escalate_todos(self.db)
        self.now += timedelta(hours=1)
        with patch.object(escalation, "read_batch", partial(escalation.read_batch, limit=1)):
            assert (await policy.flush_deferred(self.db, client=self.client))["sent"] == 3
            assert (await policy.flush_deferred(self.db, client=self.client))["sent"] == 0
        cards = {c.args[0][0]: c.args[2] for c in self.client.send_card.call_args_list}
        assert "涉及 2 位责任人" in cards["wx4"] and "合并" not in cards["wx5"]
        assert "涉及 3 位责任人" in cards["wx6"]

    async def _recon_upgrade(self, viewers):
        self.enterContext(patch.object(recon_card, "managed_recon_doc_ids", return_value=[1]))
        self.enterContext(patch.object(recon_card, "recon_view_filter", return_value=lambda u, rid: u.id in viewers))
        for uid in (4, 5):
            (await self.db.get(User, uid)).roles = "APPROVER,FINANCE"
        self.db.add(DocRecon(id=18, erp_doc_id=1, erp_doc_no="LL-1", doc_type="LL", period="2026-03",
                             issue_count=1, check_status="UNBOUND"))
        await self.db.flush()
        await recon_card.save_config(self.db, 6, {"enabled": True, "mode": "realtime", "extra_user_ids": [6],
                                                  "window_start": "10:00"})
        for kind in ("RECON_CONFIRM", "RECON_CLOSE"):
            self.db.add_all(Todo(user_id=uid, kind=kind, ref_type="docrecon", ref_id=18, title=kind,
                                 created_at=self.now - timedelta(days=3)) for uid in (1, 2))
        await self.db.flush()
        await jobs._escalate_todos(self.db)
        assert await self._send() == {"sent": 0, "failed": 0}
        self.now += timedelta(hours=1)

    async def test_recon_deferred_separates_source_events_and_checks_permissions(self):
        await self._recon_upgrade({4, 6})
        # 4 组（确认/关账 × 二级/三级），同一抄送人收到每组一张，不能按原通知分页拆散。
        with patch.object(escalation, "read_batch", partial(escalation.read_batch, limit=1)):
            for _ in range(4):
                assert await recon_card.flush_deferred(self.db, client=self.client) == {"sent": 2, "failed": 0}
        for uid in ("wx4", "wx6"):
            cards = [c.args for c in self.client.send_card.call_args_list if c.args[0] == [uid]]
            assert len(cards) == 4 and all("合并 2 条" in c[2] for c in cards)
            assert sum("RECON_CONFIRM" in c[1] for c in cards) == 2
        assert all(t.push_state == "SENT" for t in await self.db.scalars(select(Todo).where(Todo.parent_id.is_not(None))))

    async def test_recon_clears_hidden_rows_when_the_copy_recipient_also_lacks_access(self):
        await self._recon_upgrade({4})
        assert await recon_card.flush_deferred(self.db, client=self.client) == {"sent": 4, "failed": 0}
        assert all(c.args[0] == ["wx4"] for c in self.client.send_card.call_args_list)
        rows = list(await self.db.scalars(select(Todo).where(Todo.parent_id.is_not(None))))
        assert len(rows) == 12
        assert all(t.push_state == ("SENT" if t.user_id == 4 else None) for t in rows)

    async def test_notification_classification_respects_disabled_events(self):
        cases = [
            ("event", "【三级挂账】待核销退库（良品）：RM01 退 2", "RETURN_DOC"),
            ("event", "【三级挂账】待核销退库（报废）：RM02 退 1", "RETURN_DOC"),
            ("event", "【三级挂账】待开退料单", "RETURN_DOC"),
            ("line", "【三级挂账】申请被驳回，RM01 须全额退库", "OVERDUE"),
            ("line", "管理员 已解锁领用行 RM01（结存已修正）", "REVERSAL_RESULT"),
            (None, "管理员 已为您设置代理审核人 张三（03-03 至 03-04）", "DELEGATE_SET"),
        ]
        cfg = policy.normalize_policy({
            "realtime_todos": {"kinds": {"RETURN_DOC": False}},
            "instant_notices": {"subtypes": {"REVERSAL_RESULT": False, "DELEGATE_SET": False}},
        })
        for ref, title, code in cases:
            t = Todo(kind="NOTICE", is_notice=True, title=title, ref_type=ref, user_id=4)
            assert policy.classify_todo(t)[1] == code
            assert await policy.todo_card_action(self.db, t, policy=cfg) == "SKIP"

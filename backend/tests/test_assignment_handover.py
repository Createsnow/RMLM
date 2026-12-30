"""使用独立内存库验证组织变化、转交和企微例外，不连接业务数据库或企微。"""
from datetime import timedelta
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.config import settings
from app.core.errors import BizError
from app.db.models import Delegate, Event, LedgerLine, Todo, User
from app.db.schema import ensure_schema_async
from app.modules.ledger.services import assignments, lineops
from app.modules.ops.services import jobs, todo_sweep
from app.platform.common import PENDING_KEY, add_todo, kv_set
from app.platform.wecom import policy, recon_card


class TestAssignmentHandover(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(settings, "wecom_corp_id", ""))
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.addAsyncCleanup(engine.dispose)
        await ensure_schema_async(engine)
        self.db = AsyncSession(engine, expire_on_commit=False, autoflush=False)
        self.addAsyncCleanup(self.db.close)
        self.users = {}
        for uid, roles in enumerate(["USER", "USER", "KEEPER", "FINANCE", "ADMIN", "USER"], 1):
            u = User(id=uid, name=f"成员{uid}", username=f"u{uid}", wecom_userid=f"wx{uid}",
                     roles=roles, password_hash="-", manager_id=2 if uid == 1 else None)
            self.users[uid] = u
            self.db.add(u)
        self.line = LedgerLine(id=1, user_id=1, holder_id=1, code="L1", qty=12, signed=True, long_cycle=True,
                               material_id=1, project_id=1, requisition_id=1, due_date=clock.today() + timedelta(days=5))
        self.db.add(self.line)
        await self.db.flush()

    async def _tasks(self, kind):
        return list(await self.db.scalars(select(Todo).where(Todo.kind == kind, Todo.state == "OPEN")
                                          .order_by(Todo.user_id)))

    async def test_transfer_keeps_original_quarter_clock_and_retires_supervision(self):
        due = clock.now() + timedelta(days=2)
        original = await add_todo(self.db, 1, "QCONFIRM", "季度确认", "line", 1, due_at=due)
        original.created_at = due - timedelta(days=7)
        await self.db.flush()
        await jobs._escalate_todos(self.db)
        self.assertTrue(any(t.level == 2 and t.is_notice for t in await self._tasks("QCONFIRM")))
        req = await lineops.transfer_request(self.db, self.line, self.users[1], 6, "交接")
        await lineops.transfer_decide(self.db, req, self.users[6], True)
        await assignments.sync_holders(self.db)
        task, = await self._tasks("QCONFIRM")
        self.assertEqual((task.user_id, task.created_at, task.due_at), (6, original.created_at, due))
        self.assertEqual(original.state, "DONE")
        self.assertEqual(self.line.user_id, 1)

    async def test_clearing_cannot_receive_even_via_admin_but_can_reject(self):
        req = await lineops.transfer_request(self.db, self.line, self.users[1], 6, "交接")
        await kv_set(self.db, PENDING_KEY, {6: "wx6"})
        await self.db.flush()
        with self.assertRaisesRegex(BizError, "离职清零"):
            await lineops.transfer_decide(self.db, req, self.users[5], True)
        await lineops.transfer_decide(self.db, req, self.users[6], False)
        self.assertEqual(req.status, "REJECTED")
        with self.assertRaisesRegex(BizError, "离职清零"):
            await lineops.transfer_request(self.db, self.line, self.users[1], 6, "再次转交")

    async def test_delegation_expiry_and_repeated_decision(self):
        self.users[2].manager_id = self.users[6].manager_id = 5
        e = await lineops.renew_request(self.db, self.line, self.users[1], 1, "继续使用")
        delegate = Delegate(principal_id=2, agent_id=6, start_at=clock.now()-timedelta(days=1),
                            end_at=clock.now()+timedelta(days=1))
        self.db.add(delegate)
        await self.db.flush()
        await assignments.sync_line_requests(self.db)
        self.assertEqual([t.user_id for t in await self._tasks("LINE_APPROVE")], [2, 6])
        delegate.end_at = clock.now()
        await self.db.flush()
        await assignments.sync_line_requests(self.db)
        self.assertEqual([t.user_id for t in await self._tasks("LINE_APPROVE")], [2])
        # 模拟另一事务已先完成，当前 ORM 实例仍保留旧 PENDING 快照。
        await self.db.execute(update(Event).where(Event.id == e.id).values(status="REJECTED")
                              .execution_options(synchronize_session=False))
        old_due = self.line.due_date
        with self.assertRaisesRegex(BizError, "已处理"):
            await lineops.line_request_decide(self.db, e, self.users[2], True, None)
        self.assertEqual(self.line.due_date, old_due)

    async def test_role_pool_handover_keeps_eligible_initiator_without_duplicates(self):
        await lineops.return_(self.db, self.line, self.users[1], 2, None, [])
        await lineops.transfer_request(self.db, self.line, self.users[1], None, "外部", "外部接收")
        rev = Event(etype="REVERSAL", line_id=1, holder_id=1, code="L1", operator_id=5,
                    reverses_id=1, status="PENDING")
        self.db.add(rev)
        await self.db.flush()
        await assignments.sync_reversal_reviews(self.db)
        self.assertEqual([t.user_id for t in await self._tasks("REVERSAL_REVIEW")], [4, 5])
        self.users[3].roles, self.users[4].roles = "FINANCE", "KEEPER"
        await self.db.flush()
        for _ in range(2):
            await assignments.sync_reversal_reviews(self.db)
            await todo_sweep.sync_assignments(self.db)
        self.assertEqual([t.user_id for t in await self._tasks("REVERSAL_REVIEW")], [3, 5])
        self.users[5].roles = "KEEPER"
        await self.db.flush()
        await assignments.sync_reversal_reviews(self.db)
        self.assertEqual([t.user_id for t in await self._tasks("REVERSAL_REVIEW")], [3])
        self.assertFalse(lineops.can_review_reversal(rev, self.users[5]))
        with self.assertRaisesRegex(BizError, "关账复核权限"):
            await lineops.reversal_decide(self.db, rev, self.users[5], True, None)
        self.assertEqual(rev.status, "PENDING")
        for kind in ("RETURN_DOC", "TRANSFER_ASSIGN"):
            self.assertEqual([t.user_id for t in await self._tasks(kind)], [4])

    async def test_existing_second_level_actions_become_notices_and_follow_new_manager(self):
        source = await add_todo(self.db, 1, "SIGN", "待签收", "line", 1)
        old = await add_todo(self.db, 2, "SIGN", "旧二级", "line", 1, parent_id=source.id, level=2)
        self.users[1].manager_id = 6
        await self.db.flush()
        await todo_sweep.sync_assignments(self.db)
        await todo_sweep.sync_assignments(self.db)
        self.assertEqual(old.state, "DONE")
        tasks = await self._tasks("SIGN")
        self.assertEqual([(t.user_id, t.level, t.is_notice) for t in tasks], [(1, 1, False), (6, 2, True)])

    async def test_erp_copies_require_current_permission_for_each_event(self):
        await add_todo(self.db, 3, "ERP_UNPOSTED", "异常单", "erpdoc", 1)
        await add_todo(self.db, 4, "CLOSE_REMIND", "月结", "period", 202611)
        cfg = {**policy.DEFAULT_POLICY["erp_alerts"], "extra_user_ids": [2, 3, 4]}
        payload = await policy.build_channel_digest_payload(self.db, "erp_alerts", cfg)
        self.assertEqual({m["user_id"]: m["item_count"] for m in payload["messages"]}, {3: 1, 4: 2})
        self.users[4].roles = "USER"
        self.users[3].roles = "USER"
        await self.db.flush()
        await todo_sweep.sync_assignments(self.db)
        payload = await policy.build_channel_digest_payload(self.db, "erp_alerts", cfg)
        self.assertEqual({m["user_id"]: m["item_count"] for m in payload["messages"]}, {5: 2})

    async def test_copy_scope_and_expiry_are_applied_to_real_time_and_digest(self):
        t = await add_todo(self.db, 1, "OVERDUE", "L1 超期", "line", 1)
        now = clock.now()
        cfg = {"enabled": True, "mode": "realtime", "window_enabled": False,
               "weekdays": [1, 2, 3, 4, 5, 6, 7], "extra_user_ids": [2, 6],
               "personal_until": now.date().isoformat(), "personal_reason": "交接"}
        await policy.save_policy(self.db, 5, {"ledger_alerts": cfg})
        client = AsyncMock()
        await policy.send_managed_realtime_todos(self.db, "ledger_alerts", [t], client)
        self.assertEqual({c.args[0][0] for c in client.send_card.call_args_list}, {"wx1", "wx2"})
        cfg = (await policy.get_policy(self.db))["ledger_alerts"]
        payload = await policy.build_channel_digest_payload(self.db, "ledger_alerts", cfg)
        self.assertEqual({m["user_id"] for m in payload["messages"]}, {1, 2})
        cfg["personal_until"] = (now.date() - timedelta(days=1)).isoformat()
        self.assertEqual(recon_card.personal_ids(cfg), [])
        payload = await policy.build_channel_digest_payload(self.db, "ledger_alerts", cfg)
        self.assertEqual({m["user_id"] for m in payload["messages"]}, {1})

"""运维督办按当前查看者、实际企微收件人的权限展示。只使用内存库和模拟企微。"""
from datetime import timedelta
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.config import settings
from app.db.models import Todo, User
from app.db.schema import ensure_schema_async
from app.modules.ops import routes
from app.modules.ops.services import jobs, todo_sweep
from app.modules.reports.services.reports import weekly_hanging
from app.platform.wecom import policy, push


class TestOpsAlertVisibility(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.addAsyncCleanup(engine.dispose)
        await ensure_schema_async(engine)
        self.db = AsyncSession(engine, expire_on_commit=False, autoflush=False)
        self.addAsyncCleanup(self.db.close)
        self.enterContext(patch.multiple(settings, wecom_corp_id="test", wecom_agent_id=1, wecom_secret="test"))
        self.client = AsyncMock()
        self.admin, self.manager, self.reviewer, self.supervisor = [
            User(id=i, username=f"user{i}", name=f"人员{i}", roles=role, wecom_userid=f"wx{i}", password_hash="-")
            for i, role in enumerate(("ADMIN", "USER", "APPROVER", "ADMIN,APPROVER"), 1)
        ]
        self.admin.manager_id = self.supervisor.manager_id = self.manager.id
        self.db.add_all([self.admin, self.manager, self.reviewer, self.supervisor])
        await self.db.flush()

    async def test_job_failure_visible_to_admin_but_not_manager_or_reviewer(self):
        for owner in (self.admin, self.supervisor):
            self.db.add(Todo(user_id=owner.id, kind="JOB_FAIL", ref_type="jobstep", ref_id=0,
                             title="定时任务出错：内部异常详情", created_at=clock.now() - timedelta(days=3)))
        await self.db.flush()
        assert await jobs._escalate_todos(self.db) == {"todo_l2": 2, "todo_l3": 2}
        for user, stage in ((self.manager, "【二级】"), (self.reviewer, "【三级挂账】")):
            hidden = await routes.todos(user=user, db=self.db, page=1, q="内部异常")
            assert hidden == {"items": [], "total": 0, "by_kind": {}}
            page = await routes.todos(user=user, db=self.db, page=1, q="系统告警")
            assert page["total"] == 2
            for row in page["items"]:
                assert row["is_notice"] and row["ref_id"] is None
                assert row["title"].startswith(stage) and "内部异常" not in row["title"]
        # 全员查询仍可追溯两条原任务和六条督办。合并企微卡时不能从原任务恢复受限内容。
        rows = await routes.todos(user=self.admin, db=self.db, scope="all", q="内部异常")
        assert len(rows) == 8 and all("内部异常" in row["title"] for row in rows)
        # 周报读取的是原任务，不能由此看见被隐藏的三级告警详情。
        summary = (await weekly_hanging(self.db, self.reviewer))["level3"]
        details = (await weekly_hanging(self.db, self.admin))["level3"]
        assert len(summary) == len(details) == 2
        assert all("系统告警" in r["title"] and r["ref_id"] is None for r in summary)
        assert "内部异常" not in str(summary) and all("内部异常" in r["title"] for r in details)
        assert await push.push_pending(self.db, client=self.client) == {"sent": 3, "failed": 0}
        cards = {c.args[0][0]: c.args for c in self.client.send_card.await_args_list}
        assert "内部异常" in cards["wx4"][1]
        for uid, stage in (("wx2", "【二级】"), ("wx3", "【三级挂账】")):
            assert stage in cards[uid][1] and "系统告警" in cards[uid][1]
            assert "内部异常" not in str(cards[uid]) and "来源待办" not in cards[uid][2]

    async def test_reassigned_supervision_keeps_original_time_and_masks_content(self):
        self.db.add(Todo(user_id=self.admin.id, kind="JOB_FAIL", ref_type="jobstep", ref_id=0,
                         title="定时任务出错：内部异常详情", created_at=clock.now() - timedelta(hours=48)))
        await self.db.flush()
        await jobs._escalate_todos(self.db)
        original, = await routes.todos(user=self.manager, db=self.db)
        clock.advance(timedelta(minutes=15))
        self.admin.manager_id = self.reviewer.id
        await self.db.flush()
        await todo_sweep.sync_assignments(self.db)
        assert not await routes.todos(user=self.manager, db=self.db)
        reassigned, = await routes.todos(user=self.reviewer, db=self.db)
        assert reassigned["created_at"] == original["created_at"]
        assert reassigned["title"] == original["title"] and "内部异常" not in reassigned["title"]
        assert reassigned["is_notice"] and reassigned["level"] == 2

    async def test_existing_sync_notices_recheck_erp_management_on_read_and_send(self):
        self.manager.roles = self.reviewer.roles = "KEEPER"
        for user in (self.manager, self.reviewer):
            self.db.add(Todo(user_id=user.id, kind="SYNC_FAIL", ref_type="erpsync", ref_id=0, level=2,
                             is_notice=True, title="【二级】人员1：金蝶单据同步跳过 LL-009", push_state="PENDING"))
        await self.db.flush()
        # 已排队之后转岗，财务仍能查看金蝶单据，但无同步管理权限。
        self.reviewer.roles = "FINANCE"
        await self.db.flush()
        assert "LL-009" in (await routes.todos(user=self.manager, db=self.db))[0]["title"]
        assert "LL-009" not in (await routes.todos(user=self.reviewer, db=self.db))[0]["title"]
        await push.push_pending(self.db, client=self.client)
        cards = {c.args[0][0]: c.args[1] for c in self.client.send_card.await_args_list}
        assert "LL-009" in cards["wx2"] and "LL-009" not in cards["wx3"]

    async def test_former_admin_cannot_repush_primary_alert_after_role_change(self):
        alert = Todo(user_id=self.admin.id, kind="LOCKED_LINE", ref_type="line", ref_id=7,
                     title="结存异常已锁行：RM008", push_state="PENDING")
        self.db.add(alert)
        self.admin.roles = "USER"
        await self.db.flush()
        assert not await routes._syncable_wecom_todos(self.db, self.admin, [alert])
        assert not await push.build_todo_drafts(self.db, [alert])
        assert await push.push_pending(self.db, client=self.client) == {"sent": 0, "failed": 0}
        assert alert.push_state is None
        self.client.send_card.assert_not_awaited()

    async def test_folded_alerts_hide_details_without_masking_business_supervision(self):
        await policy.save_policy(self.db, self.admin.id, {"ops_alerts": {"max_per_run": 1}})
        items = [("LOCKED_LINE", "结存异常已锁行：RM001"), ("LOCKED_LINE", "结存异常已锁行：RM002"),
                 ("SIGN", "请签收物料 RM003")]
        for ref_id, (kind, title) in enumerate(items, 1):
            self.db.add(Todo(user_id=self.admin.id, kind=kind, ref_type="line", ref_id=ref_id,
                             title=title, created_at=clock.now() - timedelta(hours=48)))
        await self.db.flush()
        await jobs._escalate_todos(self.db)
        rows = await routes.todos(user=self.manager, db=self.db)
        assert len(rows) == 3 and any("RM003" in row["title"] for row in rows if row["kind"] == "SIGN")
        assert all("RM001" not in row["title"] and "RM002" not in row["title"] for row in rows)
        assert await push.push_pending(self.db, client=self.client) == {"sent": 2, "failed": 0}
        cards = [c.args for c in self.client.send_card.await_args_list]
        assert "RM003" in str(cards) and "RM001" not in str(cards) and "RM002" not in str(cards)

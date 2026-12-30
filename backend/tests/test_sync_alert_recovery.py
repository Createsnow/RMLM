"""同步失败恢复时只关闭同来源告警，保留其他业务、普通通知和无法可靠归属的历史记录。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core import scheduler
from app.db import SessionLocal
from app.db.models import Todo
from app.modules.master.services import master_sync
from app.platform.common import add_todo, close_todos_bulk, kv_get
from app.platform.wecom.sync_task import execute_sync


@pytest.mark.parametrize("source", ["wecom_sync", "material_sync"])
def test_sync_recovery_closes_only_matching_alert_chain(source):
    async def check():
        async with SessionLocal() as db:
            alerts, untouched = {}, []
            for kind in ("wecom_sync", "material_sync"):
                first = await add_todo(db, 1, "SYNC_FAIL", "同步异常", kind, 0)
                second = await add_todo(db, 2, "SYNC_FAIL", "【二级】管理员：" + first.title, kind, 0,
                                        level=2, parent_id=first.id)
                third = await add_todo(db, 3, "NOTICE", "【三级挂账】" + first.title, kind, 0, notice=True)
                first.push_state, second.push_state, third.push_state = "SENT", "PENDING", "WAIT"
                alerts[kind] = [first, second, third]
                untouched.append(await add_todo(db, 1, "NOTICE", "普通通知", kind, 0, notice=True))
                untouched.append(await add_todo(db, 1, "SYNC_FAIL", "另一任务", kind, 2))
            untouched.append(await add_todo(db, 1, "SYNC_FAIL", "企业微信通讯录同步失败：异常", "job", 0))
            untouched.append(await add_todo(db, 1, "NOTICE", "【三级挂账】金蝶物料同步失败：异常", "job", 0, notice=True))
            await db.flush()

            await close_todos_bulk(db, source, [0], ("SYNC_FAIL",))
            await db.scalars(select(Todo).execution_options(populate_existing=True))
            assert [(t.state, t.done_at is not None) for t in alerts[source]] == [("DONE", True)] * 3
            assert [t.push_state for t in alerts[source]] == ["SENT", None, None]
            other = "material_sync" if source == "wecom_sync" else "wecom_sync"
            assert all(t.state == "OPEN" for t in untouched + alerts[other])

    asyncio.run(check())


@pytest.mark.parametrize("mode", ["depts_only", "bound_only", "partial", "full"])
def test_wecom_recovery_keeps_other_sources_open(mode):
    async def check():
        async with SessionLocal() as db:
            task = await add_todo(db, 1, "SYNC_FAIL", "同步异常", "wecom_sync", 0)
            other = await add_todo(db, 1, "SYNC_FAIL", "同步异常", "material_sync", 0)
            await db.commit()
            await execute_sync(db, mode, AsyncMock(return_value={"mode": mode}))
            assert task.state == "DONE" and other.state == "OPEN"

    asyncio.run(check())


def test_unexpected_manual_material_error_records_failure_without_details(org, monkeypatch, caplog):
    reader = SimpleNamespace(fetch_materials=AsyncMock(side_effect=TypeError("private_upstream_data")))
    monkeypatch.setattr(master_sync, "make_reader", lambda: reader)
    result = org.post("keeper", "/api/master/sync/material")
    assert result.status_code == 500 and "private_upstream_data" not in result.text + caplog.text

    async def check():
        async with SessionLocal() as db:
            state = await kv_get(db, "k3_material_attempt")
            assert state["error"] == result.json()["detail"] and state["success_at"] is None
            titles = list(await db.scalars(select(Todo.title).where(Todo.ref_type == "material_sync")))
            assert titles == [state["error"]] * 2

    asyncio.run(check())


def test_scheduler_logs_summary_without_modifying_contact_report():
    contacts = {
        "checked": 4, "blocked": 1, "changes": [{"name": "成员甲"}],
        "offboard_details": [{"reason": "申请单号", "recipients": ["主管乙"]}],
        "out_of_scope": ["成员丙"], "directory_error": "成员丁读取失败", "invalid_members": ["成员戊"],
    }
    report = {"daily": {"contact_sync": contacts, "material_sync": {"created": 3}}, "monthly": {}}
    summary = scheduler._tick_summary(report)
    assert summary == {"daily": {"contact_sync": {"checked": 4, "blocked": 1}, "material_sync": {"created": 3}},
                       "monthly": {}}
    assert report["daily"]["contact_sync"]["offboard_details"][0]["recipients"] == ["主管乙"]

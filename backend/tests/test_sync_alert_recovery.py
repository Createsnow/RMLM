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
            alerts = {"wecom_sync": [], "material_sync": []}
            legacy = {"wecom_sync": [], "material_sync": []}
            untouched = []
            for kind, prefix in (("wecom_sync", "企业微信通讯录同步失败："), ("material_sync", "金蝶物料同步失败：")):
                for ref, group in (("job", legacy[kind]), (kind, alerts[kind])):
                    first = await add_todo(db, 1, "SYNC_FAIL", prefix + "异常", ref, 0)
                    second = await add_todo(db, 2, "SYNC_FAIL", "【二级】管理员：" + first.title, ref, 0,
                                            level=2, parent_id=first.id)
                    third = await add_todo(db, 3, "NOTICE", "【三级挂账】" + first.title, ref, 0, notice=True)
                    first.push_state, second.push_state, third.push_state = "SENT", "PENDING", "WAIT"
                    group.extend((first, second, third))
                untouched.append(await add_todo(db, 1, "NOTICE", "普通通知", kind, 0, notice=True))
                untouched.append(await add_todo(db, 1, "SYNC_FAIL", prefix + "另一任务", "job", 2))
            untouched.append(await add_todo(db, 1, "SYNC_FAIL", "来源不明的旧告警", "job", 0))
            untouched.append(await add_todo(db, 1, "NOTICE", "【三级挂账】其他任务", "job", 0, notice=True))
            await db.flush()

            await close_todos_bulk(db, source, [0], ("SYNC_FAIL",), include_legacy_sync=False)
            assert all(t.state == "DONE" for t in alerts[source])
            assert all(t.state == "OPEN" for t in legacy[source])
            await close_todos_bulk(db, source, [0], ("SYNC_FAIL",))
            await db.scalars(select(Todo).execution_options(populate_existing=True))
            for group in (alerts[source], legacy[source]):
                assert [(t.state, t.done_at is not None) for t in group] == [("DONE", True)] * 3
                assert [t.push_state for t in group] == ["SENT", None, None]
            other = "material_sync" if source == "wecom_sync" else "wecom_sync"
            assert all(t.state == "OPEN" for t in untouched + alerts[other] + legacy[other])

    asyncio.run(check())


def test_legacy_wecom_failure_requires_full_recovery():
    async def check():
        async with SessionLocal() as db:
            task = await add_todo(db, 1, "SYNC_FAIL", "企业微信通讯录同步失败：旧版告警", "job", 0)
            await db.commit()
            for mode in ("depts_only", "bound_only", "partial"):
                await execute_sync(db, mode, AsyncMock(return_value={"mode": mode}))
                assert task.state == "OPEN"
            await execute_sync(db, "full", AsyncMock(return_value={"mode": "full"}))
            assert task.state == "DONE"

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
    report = {"daily": {"contact_sync": contacts, "material_sync": {"created": 3}}, "weekly": {}}
    summary = scheduler._tick_summary(report)
    assert summary == {"daily": {"contact_sync": {"checked": 4, "blocked": 1}, "material_sync": {"created": 3}},
                       "weekly": {}}
    assert report["daily"]["contact_sync"]["offboard_details"][0]["recipients"] == ["主管乙"]

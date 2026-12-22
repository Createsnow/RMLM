"""同步事务、命名锁与按来源销项。外部接口和 MySQL 锁连接均使用替身。"""
import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.config import settings
from app.core.errors import BizError
from app.db import SessionLocal
from app.db.models import Todo
from app.modules.master.services import master_sync
from app.platform.common import kv_get, kv_set
from app.platform.k3cloud import K3Error
from app.platform.locks import try_mysql_lock
from app.platform.wecom import policy, sync, sync_task
from app.platform.wecom.constants import WeComError


def test_wecom_sync_exclusive_through_commit(monkeypatch):
    """首个请求已完成拉取但尚未提交时，树同步、账号核对及定时同步仍不可进入。"""
    for key in ("wecom_corp_id", "wecom_agent_id", "wecom_secret"):
        monkeypatch.setattr(settings, key, "test")
    events = []

    @asynccontextmanager
    async def lock(db, name, timeout):
        assert name == "rmlm_wecom_contacts" and timeout == 0
        events.append("lock")
        yield True
        events.append("release")

    monkeypatch.setattr(sync_task, "try_mysql_lock", lock)

    async def check():
        started, finish = asyncio.Event(), asyncio.Event()
        async with SessionLocal() as db, SessionLocal() as other:
            commit = db.commit

            async def wait_for_commit():
                started.set()
                await finish.wait()
                await commit()
                events.append("commit")

            monkeypatch.setattr(db, "commit", wait_for_commit)
            running = asyncio.create_task(sync.sync_contacts(db, client=object(), only_bound_users=True))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                for op in (sync.sync_depts, sync.sync_contacts):
                    with pytest.raises(BizError) as err:
                        await op(other, client=object())
                    assert err.value.status_code == 409
                assert await sync.daily_sync(other, client_factory=object) == {"busy": True}
            finally:
                finish.set()
                await running
            assert events == ["lock", "commit", "release"]
            assert (await kv_get(other, "wecom_sync_times"))["checked_mode"] == "bound_only"

    asyncio.run(check())


def _mysql_session():
    # AsyncSession.bind 在生产中是异步引擎，业务提交与 MySQL 锁分别占用不同连接。
    engine = MagicMock(spec=AsyncEngine)
    engine.dialect.name = "mysql"
    conn = engine.connect.return_value.__aenter__.return_value
    conn.execute = AsyncMock(return_value=SimpleNamespace(scalar=lambda: 1))
    conn.commit = AsyncMock()
    conn.invalidate = AsyncMock()
    return SimpleNamespace(bind=engine, commit=AsyncMock()), conn


def test_mysql_lock_uses_dedicated_connection_and_releases_on_error():
    async def check():
        db, conn = _mysql_session()
        with pytest.raises(RuntimeError, match="业务失败"):
            async with try_mysql_lock(db, "contacts") as acquired:
                assert acquired
                await db.commit()
                assert conn.execute.await_count == 1
                raise RuntimeError("业务失败")
        db.bind.connect.assert_called_once()
        acquire, release = conn.execute.await_args_list
        assert "GET_LOCK" in str(acquire.args[0]) and acquire.args[1] == {"name": "contacts", "timeout": 0}
        assert "RELEASE_LOCK" in str(release.args[0]) and release.args[1] == {"name": "contacts"}

    asyncio.run(check())


def test_mysql_busy_never_runs_sync_or_releases_another_lock():
    async def check():
        db, conn = _mysql_session()
        conn.execute.return_value.scalar = lambda: 0
        op = AsyncMock()
        with pytest.raises(BizError) as err:
            await sync_task.execute_sync(db, "full", op)
        assert err.value.status_code == 409
        op.assert_not_awaited()
        assert conn.execute.await_count == 1

    asyncio.run(check())


@pytest.mark.parametrize("phase", ["acquire", "commit", "release"])
def test_mysql_lock_interrupted_discards_connection(phase):
    async def check():
        db, conn = _mysql_session()
        if phase == "acquire":
            conn.execute.side_effect = asyncio.CancelledError
        elif phase == "commit":
            conn.commit.side_effect = asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            async with try_mysql_lock(db, "contacts") as acquired:
                assert acquired and phase == "release"
                conn.execute.side_effect = asyncio.CancelledError
        conn.invalidate.assert_awaited_once()

    asyncio.run(check())


async def _alerts(db):
    return sorted(await db.scalars(select(Todo.ref_type).where(Todo.state == "OPEN", Todo.kind == "SYNC_FAIL")))


@pytest.mark.parametrize("source", ["wecom_sync", "material_sync"])
def test_sync_failure_escalation_stays_in_ops_alerts(source):
    notice = Todo(kind="NOTICE", ref_type=source, title="【三级挂账】同步失败", is_notice=True)
    assert policy.classify_todo(notice) == ("ops_alerts", "SYNC_FAIL", True)


def test_manual_material_failure_persists_without_exposing_upstream_data(org, monkeypatch, caplog):
    reader = SimpleNamespace(fetch_materials=AsyncMock(return_value=[]))
    monkeypatch.setattr(master_sync, "make_reader", lambda: reader)

    async def inspect_attempt(failed):
        async with SessionLocal() as db:
            state = await kv_get(db, "k3_material_attempt")
            assert bool(state.get("error")) == failed and "private_query" not in str(state)
            assert await _alerts(db) == (["material_sync"] * 2 if failed else [])
            titles = await db.scalars(select(Todo.title).where(Todo.kind == "SYNC_FAIL"))
            assert all("private_query" not in title for title in titles)
            return state

    path = "/api/master/sync/material"
    org.ok(org.post("keeper", path))
    success = asyncio.run(inspect_attempt(False))
    clock.advance(timedelta(minutes=15))
    reader.fetch_materials.side_effect = K3Error("upstream URL with private_query")
    for _ in range(2):
        result = org.post("keeper", path)
        assert result.status_code == 502 and "private_query" not in result.text
    assert "private_query" not in caplog.text
    failure = asyncio.run(inspect_attempt(True))
    assert failure["success_at"] == success["success_at"] < failure["attempt_at"]
    reader.fetch_materials.side_effect = None
    org.ok(org.post("keeper", path))
    asyncio.run(inspect_attempt(False))


def test_wecom_and_material_sync_keep_separate_failures(org, monkeypatch, caplog):
    for key in ("k3_server_url", "k3_acct_id", "k3_username", "k3_app_id", "k3_app_secret"):
        monkeypatch.setattr(settings, key, "test")
    reader = SimpleNamespace(fetch_materials=AsyncMock(return_value=[]))
    monkeypatch.setattr(master_sync, "make_reader", lambda: reader)

    async def check():
        async with SessionLocal() as db:
            async def fail():
                await kv_set(db, "wecom_partial_write", True)
                raise WeComError("上游响应 access_token=hidden", 60020)

            await master_sync.daily_sync(db)
            await db.commit()
            initial = await kv_get(db, "k3_material_attempt")
            clock.advance(timedelta(minutes=10))
            with pytest.raises(BizError) as err:
                await sync_task.execute_sync(db, "depts_only", fail)
            assert err.value.status_code == 502 and "hidden" not in err.value.detail
            assert not await kv_get(db, "wecom_partial_write")
            assert await _alerts(db) == ["wecom_sync"] * 2
            failed = await sync_task.execute_sync(db, "full", fail, daily=True)
            assert "60020" in failed["error"]
            assert "hidden" not in caplog.text
            reader.fetch_materials.side_effect = K3Error("物料读取错误")
            assert "error" in await master_sync.daily_sync(db)
            await db.commit()
            state = await kv_get(db, "k3_material_attempt")
            assert state["success_at"] == initial["success_at"] < state["attempt_at"]
            assert state["error"]
            assert await _alerts(db) == ["material_sync"] * 2 + ["wecom_sync"] * 2
            times = await kv_get(db, "wecom_sync_times")
            assert set(times["failures"]) == {"full", "depts_only"} and "hidden" not in str(times)

            # 恢复部门树、局部节点和账号核对均不能替全范围失败销项。
            for mode in ("depts_only", "partial", "bound_only"):
                await sync_task.execute_sync(db, mode, AsyncMock(return_value={"mode": mode}))
            assert set((await kv_get(db, "wecom_sync_times"))["failures"]) == {"full"}
            assert await _alerts(db) == ["material_sync"] * 2 + ["wecom_sync"] * 2
            await sync_task.execute_sync(db, "full", AsyncMock(return_value={"mode": "full"}), daily=True)
            assert not (await kv_get(db, "wecom_sync_times"))["failures"]
            assert await _alerts(db) == ["material_sync"] * 2
            reader.fetch_materials.side_effect = None
            await master_sync.sync_materials(db)
            await db.commit()
            assert not await _alerts(db)
            assert not (await kv_get(db, "k3_material_attempt")).get("error")

    asyncio.run(check())


def test_partial_failures_recover_only_when_covered(org):
    async def check():
        async with SessionLocal() as db:
            async def run(dept, **extra):
                result = {"mode": "partial", "synced_depts": [dept], **extra}
                await sync_task.execute_sync(db, "partial", AsyncMock(return_value=result), dept_ids=[dept])

            await run(20)
            before = await kv_get(db, "wecom_sync_times")
            clock.advance(timedelta(minutes=15))
            await run(10, directory_incomplete=True, directory_error="permission denied", incomplete_depts=[10, 11])
            latest = await kv_get(db, "wecom_sync_times")
            assert latest["checked_at"] == before["checked_at"] < latest["attempt_at"]
            with pytest.raises(BizError):
                await sync_task.execute_sync(db, "partial", AsyncMock(side_effect=WeComError("timeout")), dept_ids=[10])
            await run(20)
            assert (await kv_get(db, "wecom_directory_stale"))["dept_ids"] == [10]
            assert set((await kv_get(db, "wecom_sync_times"))["failures"]) == {"partial:10"}
            assert await _alerts(db) == ["wecom_sync"] * 2
            await sync.mark_complete(db, {10})
            await run(10)
            assert (await kv_get(db, "wecom_sync_times"))["failures"]["partial:10"]["dept_ids"] == [11]
            assert await _alerts(db) == ["wecom_sync"] * 2
            await run(11)
            assert not await _alerts(db)

    asyncio.run(check())

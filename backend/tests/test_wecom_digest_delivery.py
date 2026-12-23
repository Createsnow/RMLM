"""企微汇总的个人基线、按人重试与手动发送隔离。仅用内存库和本地假客户端。"""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import clock
from app.core.config import settings
from app.core.errors import BizError
from app.db import Base
from app.db.models import DocRecon, SysSetting, Todo, User
from app.platform.common import JobState, get_job, put_job
from app.platform.wecom import policy, recon_card
from app.platform.wecom.constants import WeComError


class FakeClient:
    def __init__(self):
        self.fail = set()
        self.sent = []

    async def send_card(self, users, title, desc, url, btntxt="查看"):
        if users[0] in self.fail:
            raise WeComError("模拟投递失败")
        self.sent.extend(users)


@pytest_asyncio.fixture
async def db(monkeypatch):
    monkeypatch.setattr(settings, "wecom_corp_id", "ww-test")
    monkeypatch.setattr(settings, "wecom_agent_id", "123")
    monkeypatch.setattr(settings, "wecom_secret", "test")
    monkeypatch.setattr(clock, "_fixed", datetime(2026, 11, 2, 9))
    # 这里隔离测试已确认可见的单据，正式对账范围和权限由对账集成测试覆盖。
    monkeypatch.setattr(recon_card, "managed_recon_doc_ids", lambda: select(DocRecon.erp_doc_id))

    async def allow_test_records(_db, records):
        return lambda user, rid: True

    monkeypatch.setattr(recon_card, "recon_view_filter", allow_test_records)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            tables = [model.__table__ for model in (User, SysSetting, Todo, DocRecon)]
            await conn.run_sync(Base.metadata.create_all, tables=tables)
        async with AsyncSession(engine, autoflush=False, expire_on_commit=False) as session:
            for uid in (1, 2, 3, 4):
                session.add(User(id=uid, username=f"u{uid}", name=f"测试{uid}", password_hash="test",
                                 roles="ADMIN", wecom_userid=f"wx{uid}" if uid != 4 else None))
            await session.flush()
            yield session
    finally:
        await engine.dispose()


def _seed(db, channel):
    items = []
    for i, uid in enumerate((1, 2, 1), 1):
        if channel == "recon":
            item = DocRecon(id=i, erp_doc_id=i, erp_doc_no=f"LL-{i}", doc_type="LL", period="2026-11",
                            issue_count=1, owner_id=uid, check_status="QTY_MISMATCH")
        else:
            kind, ref = ("ERP_UNBOUND", "erpline") if channel == "erp_alerts" else ("OVERDUE", "line")
            item = Todo(id=i, user_id=uid, kind=kind, ref_type=ref, ref_id=i, title=f"待处理 {i}")
        db.add(item)
        items.append(item)
    return items


def _change(item):
    if isinstance(item, DocRecon):
        item.issue_count += 1
    else:
        item.title += " 内容更新"


@pytest.mark.asyncio
@pytest.mark.parametrize("channel", ["recon", "erp_alerts", "ledger_alerts"])
async def test_personal_changes_cc_binding_and_manual_confirmation(db, channel):
    items = _seed(db, channel)
    await db.flush()
    job_name = recon_card.DIGEST_JOB if channel == "recon" else policy.DIGEST_JOB_BY_CHANNEL[channel]
    cfg = {"enabled": True, "mode": "digest", "schedule_type": "interval", "interval_minutes": 60,
           "only_on_change": True, "digest_max_items": 1, "extra_user_ids": [4]}
    client = FakeClient()

    async def send(**kwargs):
        client.sent.clear()
        return await policy.send_channel_digest(db, channel, draft_config=cfg, client=client, **kwargs)

    # 旧通道的全局签名不能代替逐人成功记录。
    await put_job(db, JobState(name=job_name, last_result='{"signature":"old"}'))
    assert (await send())["sent"] == 2
    assert client.sent == ["wx1", "wx2"]
    clock.advance(timedelta(hours=1))
    assert (await send())["unchanged_count"] == 2
    assert client.sent == []

    cfg["extra_user_ids"].append(3)
    clock.advance(timedelta(hours=1))
    assert (await send())["sent"] == 1
    assert client.sent == ["wx3"]
    (await db.get(User, 4)).wecom_userid = "wx4"
    await db.flush()
    clock.advance(timedelta(hours=1))
    await send()
    assert client.sent == ["wx4"]

    # 用户 1 的第 2 条未显示在卡片中。其业务内容有变化时，也应发给本人和两名抄送人。
    _change(items[0])
    await db.flush()
    previous = await get_job(db, job_name)
    clock.advance(timedelta(minutes=35))
    preview = await policy.preview_channel_digest(db, channel, cfg, reviewer_id=3)
    assert preview["recipient_count"] == 4 and client.sent == ["wx4"]
    token = preview["confirm_token"]
    clock.advance(timedelta(minutes=1))
    assert (await send(force=True, confirm_token=token))["manual"]
    assert client.sent == ["wx1", "wx2", "wx3", "wx4"]
    assert await get_job(db, job_name) == previous
    _change(items[0])
    await db.flush()
    with pytest.raises(BizError, match="重新预览"):
        await send(force=True, confirm_token=token)
    assert client.sent == []
    clock.advance(timedelta(minutes=24))
    assert (await send())["unchanged_count"] == 1
    assert client.sent == ["wx1", "wx3", "wx4"]

    (await db.get(User, 2)).wecom_userid = "wx2-new"
    await db.flush()
    clock.advance(timedelta(hours=1))
    await send()
    assert client.sent == ["wx2-new"]

    for item in items:
        item.state = "CLOSED" if channel == "recon" else "DONE"
    await db.flush()
    clock.advance(timedelta(hours=1))
    assert (await send())["skipped"]
    assert client.sent == []
    items[0].state = "PENDING" if channel == "recon" else "OPEN"
    await db.flush()
    clock.advance(timedelta(hours=1))
    await send()
    assert client.sent == ["wx1", "wx3", "wx4"]


@pytest.mark.asyncio
@pytest.mark.parametrize("schedule", ["daily_times", "interval"])
@pytest.mark.parametrize("only_changed", [False, True])
async def test_retry_only_failed_in_same_slot_and_preserve_next_schedule(db, schedule, only_changed):
    _seed(db, "ledger_alerts")
    await db.flush()
    cfg = {"enabled": True, "mode": "digest", "schedule_type": schedule, "interval_minutes": 60,
           "daily_times": ["09:00", "10:00"], "only_on_change": only_changed}
    client = FakeClient()

    async def send():
        client.sent.clear()
        return await policy.send_channel_digest(db, "ledger_alerts", draft_config=cfg, client=client)

    client.fail.add("wx2")
    initial = await send()
    assert initial["sent"] == 1 and initial["failed"] == 1 and client.sent == ["wx1"]
    clock.advance(timedelta(minutes=15))
    client.fail.clear()
    assert (await send())["sent"] == 1
    assert client.sent == ["wx2"]
    clock.advance(timedelta(minutes=15))
    assert (await send())["skipped"] == "未到定时推送时间"
    assert client.sent == []
    clock.advance(timedelta(minutes=30))
    await send()
    assert client.sent == ([] if only_changed else ["wx1", "wx2"])


@pytest.mark.asyncio
async def test_manual_before_first_empty_report_does_not_create_scheduled_state(db):
    cfg = {"enabled": True, "mode": "digest", "schedule_type": "daily_times", "daily_times": ["09:00", "10:00"],
           "only_on_change": True, "skip_when_empty": False, "extra_user_ids": [3]}
    client = FakeClient()
    preview = await policy.preview_channel_digest(db, "ledger_alerts", cfg, reviewer_id=3)
    await policy.send_channel_digest(db, "ledger_alerts", draft_config=cfg, client=client,
                                     force=True, confirm_token=preview["confirm_token"])
    assert client.sent == ["wx3"]
    assert await db.scalar(select(SysSetting.key)) is None
    await policy.send_channel_digest(db, "ledger_alerts", draft_config=cfg, client=client)
    assert client.sent == ["wx3", "wx3"]
    clock.advance(timedelta(hours=1))
    status = await policy.send_channel_digest(db, "ledger_alerts", draft_config=cfg, client=client)
    assert status["unchanged_count"] == 1 and status["sent"] == 0


@pytest.mark.asyncio
async def test_failed_recipient_no_longer_eligible_is_not_retried(db):
    _seed(db, "erp_alerts")
    await db.flush()
    cfg = {"enabled": True, "mode": "digest", "daily_times": ["09:00"], "only_on_change": False}
    client = FakeClient()
    client.fail.add("wx2")
    result = await policy.send_channel_digest(db, "erp_alerts", draft_config=cfg, client=client)
    assert result["failed"] == 1 and client.sent == ["wx1"]
    (await db.get(User, 2)).active = False
    await db.flush()
    clock.advance(timedelta(minutes=15))
    client.fail.clear()
    result = await policy.send_channel_digest(db, "erp_alerts", draft_config=cfg, client=client)
    assert result["sent"] == 0 and client.sent == ["wx1"]

"""管理员启动改密只作用于明确指定的有效管理员，重复启动不能挤掉新会话。"""
import asyncio

import pytest
from sqlalchemy import select, update

from app.core.config import Settings, settings
from app.core.security import verify_password
from app.db import SessionLocal
from app.db.models import User
from app.main import init_db
from tests.conftest import PW, ids

NEW_PW = "New#Pass=2026!"


def test_admin_password_sync_is_opt_in(monkeypatch):
    monkeypatch.delenv("RMLM_ADMIN_PASSWORD_SYNC", raising=False)
    assert Settings().admin_password_sync is False
    monkeypatch.setenv("RMLM_ADMIN_PASSWORD_SYNC", "1")
    assert Settings().admin_password_sync is True


def test_admin_creation_and_disabled_sync(monkeypatch):
    monkeypatch.setattr(settings, "admin_password_sync", False)
    monkeypatch.setattr(settings, "admin_username", "first_admin")
    monkeypatch.setattr(settings, "admin_password", PW)
    asyncio.run(init_db())
    before = ids(User, username="first_admin")
    assert "ADMIN" in before.role_set and verify_password(PW, before.password_hash)

    monkeypatch.setattr(settings, "admin_password", NEW_PW)
    asyncio.run(init_db())
    after = ids(User, username="first_admin")
    assert (after.password_hash, after.token_version) == (before.password_hash, before.token_version)


@pytest.mark.parametrize("password", ["", "admin123", " " * 8, "short", "密" * 25])
def test_sync_rejects_invalid_password_before_writing(org, monkeypatch, password):
    monkeypatch.setattr(settings, "admin_username", "admin")
    monkeypatch.setattr(settings, "admin_password", password)
    monkeypatch.setattr(settings, "admin_password_sync", True)
    before = ids(User, username="admin")
    with pytest.raises(RuntimeError, match="RMLM_ADMIN_PASSWORD_SYNC"):
        asyncio.run(init_db())
    after = ids(User, username="admin")
    assert (after.password_hash, after.token_version) == (before.password_hash, before.token_version)


def test_sync_revokes_only_target_sessions_once(org, monkeypatch):
    org.login("admin")
    org.login("admin2")
    before = ids(User, username="admin2")
    monkeypatch.setattr(settings, "admin_username", "admin2")
    monkeypatch.setattr(settings, "admin_password", NEW_PW)
    monkeypatch.setattr(settings, "admin_password_sync", True)
    asyncio.run(init_db())
    after = ids(User, username="admin2")
    assert after.token_version == before.token_version + 1
    assert org.get("admin2", "/api/auth/me").status_code == 401
    assert org.get("admin", "/api/auth/me").status_code == 200
    assert org.c.post("/api/auth/login", json={"username": "admin2", "password": PW}).status_code == 401
    org.ok(org.c.post("/api/auth/login", json={"username": "admin2", "password": NEW_PW}))

    asyncio.run(init_db())
    again = ids(User, username="admin2")
    assert (again.password_hash, again.token_version) == (after.password_hash, after.token_version)


@pytest.mark.parametrize("username", ["missing", "ADMIN", "a1", "admin2"])
def test_sync_skips_ineligible_accounts(org, monkeypatch, username):
    async def accounts():
        async with SessionLocal() as db:
            return (await db.execute(select(User.username, User.roles, User.active, User.password_hash,
                                            User.token_version).order_by(User.id))).all()

    async def disable_admin():
        async with SessionLocal() as db:
            await db.execute(update(User).where(User.username == "admin2").values(active=False))
            await db.commit()

    if username == "admin2":
        asyncio.run(disable_admin())
    monkeypatch.setattr(settings, "admin_username", username)
    monkeypatch.setattr(settings, "admin_password", NEW_PW)
    monkeypatch.setattr(settings, "admin_password_sync", True)
    before = asyncio.run(accounts())
    asyncio.run(init_db())
    assert asyncio.run(accounts()) == before

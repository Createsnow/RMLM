"""企微离职核对：顺序无关、待办改派及管理交接提示。"""
import asyncio

import pytest
from sqlalchemy import select

from app.core.errors import BizError
from app.db import SessionLocal
from app.db.models import Todo, User
from app.platform.common import PENDING_KEY, add_todo, kv_get, kv_set, users_with_role
from app.platform.policies.eligibility import eligible_ids, is_clearing
from app.platform.wecom.directory import status
from app.platform.wecom.offboarding import apply_offboarding

from .helpers import make_req


async def _users(db, *names):
    users = {u.username: u for u in await db.scalars(select(User))}
    for name in names:
        users[name].wecom_userid = name
    await db.flush()
    return users


async def _open(db, uid):
    return list(await db.scalars(select(Todo).where(
        Todo.kind == "OFFBOARD", Todo.state == "OPEN", Todo.ref_type == "user", Todo.ref_id == uid,
    ).order_by(Todo.id)))


@pytest.mark.parametrize("manager_first", [True, False])
def test_offboard_order_and_repeat(org, ref, manager_first):
    req = make_req(org, ref)

    async def check():
        async with SessionLocal() as db:
            people = await _users(db, "a1", "lead_a", "admin2")
            employee, manager = people["a1"], people["lead_a"]
            targets = [employee, manager, people["admin2"]]
            if manager_first:
                targets.reverse()
            result = await apply_offboarding(db, list(people.values()), targets, {
                "a1": {"status": 5}, "lead_a": {"status": 2},
            }, {"admin2"})
            assert result["deactivated"] == 2 and not manager.active and not people["admin2"].active
            assert result["blocked"] == 1 and result["unrouted"] == 0 and employee.active and not employee.frozen
            row = next(x for x in result["offboard_details"] if x["user_id"] == employee.id)
            assert req["no"] in row["reason"] and "待审核申请" in row["reason"]
            assert row["recipient_role"] == "admin" and row["recipients"] == ["管理员（admin）"]
            first, = await _open(db, employee.id)
            assert first.user_id == people["admin"].id
            await apply_offboarding(db, list(people.values()), [employee], {"a1": {"status": 5}}, set())
            assert await _open(db, employee.id) == [first]
            assert (await status(db))["offboard_pending_ids"] == [employee.id]

    asyncio.run(check())


def test_missing_binding_limits_only_unverified_employee_until_wecom_confirms(org, ref):
    make_req(org, ref)

    async def check():
        async with SessionLocal() as db:
            people = await _users(db, "a1", "lead_a")
            employee, manager = people["a1"], people["lead_a"]
            users = list(people.values())
            assert not await is_clearing(db, employee)
            task = await add_todo(db, manager.id, "OFFBOARD", "离职清零", "user", employee.id)
            assert await is_clearing(db, employee) and not await is_clearing(db, manager)
            assert employee.id not in await eligible_ids(db)
            assert employee not in await users_with_role(db, "USER")
            with pytest.raises(BizError, match="离职清零绑定缺失"):
                await apply_offboarding(db, users, [manager], {}, set())
            assert task.state == "OPEN" and await kv_get(db, PENDING_KEY) is None
            await apply_offboarding(db, users, [employee], {"a1": {"status": 5}}, set())
            assert await kv_get(db, PENDING_KEY) == {str(employee.id): employee.wecom_userid}
            assert await is_clearing(db, employee)

    asyncio.run(check())


def test_offboard_reassign_recover_only_on_positive_status(org, ref):
    make_req(org, ref)
    make_req(org, ref, who="lead_a")

    async def check():
        async with SessionLocal() as db:
            people = await _users(db, "a1", "lead_a")
            users = list(people.values())
            employee, manager = people["a1"], people["lead_a"]
            # 上级本人有未清事项虽保留启用，也不能再接收下属的待办。
            await kv_set(db, PENDING_KEY, {employee.id: employee.wecom_userid})
            first = await add_todo(db, manager.id, "OFFBOARD", "离职清零", "user", employee.id)
            first.push_state = "WAIT"
            child = await add_todo(db, people["head"].id, "OFFBOARD", "清零升级", "user", employee.id,
                                   level=2, parent_id=first.id)
            assert (await status(db))["offboard_pending_ids"] == [employee.id]
            result = await apply_offboarding(db, users, [employee, manager], {
                "a1": {"status": 5}, "lead_a": {"status": 5},
            }, set())
            assert result["blocked"] == 2 and manager.active
            assert first.state == child.state == "DONE" and first.push_state is None
            admins = await _open(db, employee.id)
            assert {t.user_id for t in admins} == {people["admin"].id, people["admin2"].id}
            # 局部同步没覆盖上级或 60011 无权读取，不能推断此前的离职状态解除。
            for targets, infos in [([employee], {"a1": {"status": 5}}), ([employee, manager], {})]:
                result = await apply_offboarding(db, users, targets, infos, set())
                assert not result["recovered"] and await _open(db, employee.id) == admins
            result = await apply_offboarding(db, users, [employee, manager], {
                "a1": {"status": 5}, "lead_a": {"status": 1},
            }, set())
            assert result["recovered"] == 1 and not await _open(db, manager.id)
            assert all(t.state == "DONE" for t in admins)
            current, = await _open(db, employee.id)
            assert current.user_id == manager.id
            result = await apply_offboarding(db, users, [employee], {"a1": {"status": 1}}, set())
            assert result["recovered"] == 1 and not await _open(db, employee.id)
            assert not (await status(db))["offboard_pending_ids"]

    asyncio.run(check())


def test_admin_handover_warning_never_grants_or_extends_access(org, ref):
    make_req(org, ref)

    async def check():
        async with SessionLocal() as db:
            people = await _users(db, "admin", "a1")
            people["admin2"].active = False
            employee, admin = people["a1"], people["admin"]
            employee.manager_id = admin.id
            await db.flush()
            assert (await status(db))["admin_guard"] == {
                "active_count": 1, "local_count": 0, "needs_handover": True,
            }
            roles = {k: u.roles for k, u in people.items()}
            stats = await apply_offboarding(db, list(people.values()), [employee, admin], {"a1": {"status": 2}}, {"admin"})
            assert stats["unrouted"] == 1 and not await _open(db, employee.id)
            assert not admin.active and roles == {k: u.roles for k, u in people.items()}
            guard = await status(db)
            assert guard["offboard_pending_ids"] == [employee.id]
            assert guard["admin_guard"] == stats["admin_guard"] == {
                "active_count": 0, "local_count": 0, "needs_handover": True,
            }
            employee.wecom_userid = "replacement"
            await db.flush()
            assert not (await status(db))["offboard_pending_ids"]

    asyncio.run(check())


def test_offboard_partial_excludes_confirmed_departed_leader_without_changing_him(org, ref):
    make_req(org, ref)

    async def check():
        async with SessionLocal() as db:
            people = await _users(db, "a1", "lead_a")
            employee, manager = people["a1"], people["lead_a"]
            result = await apply_offboarding(db, list(people.values()), [employee], {
                "a1": {"status": 2}, "lead_a": {"status": 5},
            }, set())
            assert manager.active and not result["deactivated"]
            assert result["offboard_details"][0]["recipient_role"] == "admin"
            assert {t.user_id for t in await _open(db, employee.id)} == {people["admin"].id, people["admin2"].id}

    asyncio.run(check())

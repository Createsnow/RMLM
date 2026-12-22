"""点选和批量开通在提交时重新核验目录，手工建号继续独立工作。"""
import asyncio

from app import db as dbmod
from app.db.models import User, WeComMember
from app.platform.common import kv_set
from app.platform.wecom.availability import mark_complete, mark_incomplete
from app.platform.wecom.offboarding import PENDING_KEY


def _directory():
    async def seed():
        async with dbmod.SessionLocal() as db:
            db.add_all([
                WeComMember(userid="valid", name="成员甲", emp_no="E01", dept_ids=[1]),
                WeComMember(userid="pending", name="成员乙", status=4, dept_ids=[1]),
                WeComMember(userid="disabled", name="成员丙", status=2, dept_ids=[1]),
                WeComMember(userid="quit", name="成员丁", status=5, dept_ids=[1]),
                WeComMember(userid="outside", name="成员戊", in_scope=False, dept_ids=[3]),
                WeComMember(userid="stale", name="成员己", dept_ids=[2]),
            ])
            await mark_incomplete(db, [2], False, "部门读取失败")
            await db.commit()

    asyncio.run(seed())


def _pick(userid, **overrides):
    return {
        "username": "picked", "name": "目录账号",
        "directory_userid": userid, "wecom_userid": userid, **overrides,
    }


def test_directory_pick_rechecks_new_and_existing_accounts(org):
    _directory()
    endpoint = "/api/users"
    for uid in ("missing", "disabled", "quit", "outside", "stale"):
        assert org.post("admin", endpoint, _pick(uid)).status_code == 409
    assert org.post("admin", endpoint, _pick("valid", wecom_userid="pending")).status_code == 409
    created = org.ok(org.post("admin", endpoint, _pick("valid", emp_no="E01")))
    assert created["wecom_userid"] == "valid"
    assert org.post("admin", endpoint, _pick("valid", username="other")).status_code == 400

    # 手工建号和已绑定账号的常规编辑不依赖目录。
    manual = {"username": "manual", "name": "手工账号", "wecom_userid": "external"}
    account = org.ok(org.post("admin", endpoint, manual))
    edited = org.ok(org.put("admin", f"/api/users/{account['id']}", {**manual, "title": "工程师"}))
    assert edited["title"] == "工程师"
    assert org.put("admin", f"/api/users/{account['id']}", _pick("pending", username="manual")).status_code == 409

    target = org.ok(org.post("admin", endpoint, {"username": "local", "name": "成员乙"}))
    url = f"/api/users/{target['id']}"
    for uid in ("outside", "stale", "disabled"):
        assert org.put("admin", url, _pick(uid, username="local")).status_code == 409
    assert org.ok(org.put("admin", url, _pick("pending", username="local")))["wecom_userid"] == "pending"


def test_directory_pick_prevents_overwriting_conflicting_employee_id(org):
    _directory()
    original = {"username": "local", "name": "成员甲", "emp_no": "E99"}
    account = org.ok(org.post("admin", "/api/users", original))
    resp = org.put("admin", f"/api/users/{account['id']}", _pick("valid", username="local", emp_no="E01"))
    assert resp.status_code == 409 and "工号不一致" in resp.json()["detail"]
    user = org.ok(org.get("admin", "/api/users?q=local"))[0]
    assert user["emp_no"] == "E99" and not user["wecom_userid"]


def test_pending_clearance_manager_not_assigned_to_new_members(org, ref):
    _directory()
    manager_id = ref.user("lead_a")

    async def departed():
        async with dbmod.SessionLocal() as db:
            (await db.get(User, manager_id)).wecom_userid = "former"
            (await db.get(WeComMember, "valid")).direct_leader = "former"
            await kv_set(db, PENDING_KEY, {manager_id: "former"})
            await db.commit()

    asyncio.run(departed())
    directory = org.ok(org.get("admin", "/api/admin/wecom/directory"))
    member = next(m for m in directory["members"] if m["userid"] == "valid")
    assert member["direct_leader_user_id"] is None
    assert org.post("admin", "/api/users", _pick("valid", manager_id=manager_id)).status_code == 409
    path = "/api/admin/wecom/provision"
    assert org.post("admin", path, {"userids": ["valid"], "manager_id": manager_id}).status_code == 409
    result = org.ok(org.post("admin", path, {"userids": ["valid", "pending"]}))
    assert result["created"] == 2 and all(u["manager_id"] is None for u in result["users"])


def test_batch_rechecks_directory_and_explains_every_skip(org):
    _directory()
    org.ok(org.post("admin", "/api/users", _pick("valid")))
    url = "/api/admin/wecom/provision"
    requested = ["valid", "pending", "disabled", "quit", "missing", "outside", "stale", "pending"]
    batch = org.ok(org.post("admin", url, {"userids": requested}))
    assert batch["created"] == 1 and batch["skipped"] == 7
    assert batch["users"][0]["wecom_userid"] == "pending"
    assert [(x["userid"], x["code"]) for x in batch["skipped_details"]] == [
        ("valid", "bound"), ("disabled", "inactive"), ("quit", "inactive"), ("missing", "missing"),
        ("outside", "out_of_scope"), ("stale", "stale"), ("pending", "duplicate"),
    ]
    assert all(x["reason"] for x in batch["skipped_details"])
    skipped = org.ok(org.post("admin", url, {"userids": ["outside", "stale"]}))
    assert skipped["created"] == 0 and skipped["skipped"] == 2 and skipped["initial_password"] is None
    assert org.post("admin", url, {"userids": ["stale"]}).status_code == 400

    async def recover():
        async with dbmod.SessionLocal() as db:
            await mark_complete(db, {2})
            await db.commit()

    asyncio.run(recover())
    retry = org.ok(org.post("admin", url, {"userids": ["stale"]}))
    assert retry["created"] == 1 and not retry["skipped_details"]

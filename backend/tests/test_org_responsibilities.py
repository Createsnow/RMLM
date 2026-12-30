"""通过真实请求检查换岗、清零与组织目录的边界。"""
import asyncio

from sqlalchemy import select

from app import db as dbmod
from app.db.models import User
from app.platform.wecom.offboarding import apply_offboarding

from .helpers import issue, make_req


def _sync(name, status):
    async def run():
        async with dbmod.SessionLocal() as db:
            users = list(await db.scalars(select(User)))
            person = next(u for u in users if u.username == name)
            wx = person.wecom_userid = f"wx.{name}"
            await db.flush()
            stats = await apply_offboarding(db, users, [person], {wx: {"status": status}}, set())
            await db.commit()
            return stats
    return asyncio.run(run())


def test_directory_and_business_options_are_separate(org, ref):
    for path in ("/users", "/roles", "/permissions", "/user-options?purpose=staff", "/master/sync/status",
                 "/erp/docs/sync/status"):
        assert org.get("a1", "/api" + path).status_code == 403, path
    directory = org.ok(org.get("admin", "/api/users"))
    assert "roles" in directory[0] and "wecom_userid" in directory[0]
    opts = org.ok(org.get("a1", "/api/user-options?purpose=apply"))
    assert {u["id"] for u in opts} == {ref.user("a1"), ref.user("a2")}
    assert all(set(u) == {"id", "name", "display_ref", "frozen"} for u in opts)
    assert all(set(u) == {"id", "name", "display_ref"} for u in org.ok(org.get("a1", "/api/user-options")))
    for url in ("/api/materials", "/api/materials?q=CABLE", "/api/projects"):
        row = org.ok(org.get("a1", url))[0]
        assert not {"source", "unit_price", "erp_id", "synced_at"}.intersection(row)
    assert "unit_price" in org.ok(org.get("keeper", "/api/materials"))[0]


def test_clearance_suspends_authority_for_existing_sessions_and_recovers(org, ref):
    own = make_req(org, ref, who="head")
    other = make_req(org, ref, who="lead_a")
    assert "req:approve" in org.ok(org.get("head", "/api/auth/me"))["perms"]
    assert org.ok(org.get("head", f"/api/requisitions/{other['id']}"))["can_approve"] is True
    assert _sync("head", 5)["blocked"] == 1
    me = org.ok(org.get("head", "/api/auth/me"))
    assert me["clearance_only"] and not me["is_manager"]
    assert not me["roles"] and not me["perms"] and not me["delegated_by"]
    assert org.post("head", "/api/requisitions", {}).status_code == 403
    assert org.post("head", f"/api/requisitions/{other['id']}/decide", {"approve": True}).status_code == 403
    assert org.get("head", "/api/requisitions?scope=approve").status_code == 403
    view = org.ok(org.get("head", f"/api/requisitions/{own['id']}"))
    assert view["can_cancel"] and not view["can_delete"] and not view["can_edit"]
    assert org.c.delete(f"/api/requisitions/{own['id']}", headers=org._h("head")).status_code == 403
    assert ref.user("head") not in {u["id"] for u in org.ok(org.get("a1", "/api/user-options"))}
    org.ok(org.post("head", f"/api/requisitions/{own['id']}/cancel"))
    assert _sync("head", 1)["recovered"] == 1
    me = org.ok(org.get("head", "/api/auth/me"))
    assert not me["clearance_only"] and "req:approve" in me["perms"]
    assert org.ok(org.get("head", f"/api/requisitions/{other['id']}"))["can_approve"] is True


def test_clearance_can_sign_and_transfer_out_but_cannot_accept(org, ref):
    line = issue(org, ref, sign=False)
    other = issue(org, ref, who="a2")
    org.ok(org.post("a2", f"/api/lines/{other['id']}/transfer", {"to_user_id": ref.user("a1"), "reason": "交接"}))
    events = org.ok(org.get("a2", f"/api/lines/{other['id']}"))["events"]
    tid = next(e["id"] for e in events if e["etype"] == "TRANSFER_REQ")
    assert _sync("a1", 5)["blocked"] == 1
    assert org.post("a1", f"/api/transfers/{tid}/decide?accept=true").status_code in (400, 403)
    org.ok(org.post("a1", f"/api/transfers/{tid}/decide?accept=false"))
    path = f"/api/lines/{line['id']}"
    org.ok(org.post("a1", path + "/sign", {"photos": [org.photo("a1")]}))
    assert org.post("a1", path + "/consume", {}).status_code == 403
    assert org.post("a1", path + "/scrap", {}).status_code == 403
    org.ok(org.post("a1", path + "/transfer", {"to_user_id": ref.user("a2"), "reason": "离职清零"}))


def test_role_change_preview_and_dict_reassignment(org, ref):
    issue(org, ref)
    pending = make_req(org, ref)
    req = make_req(org, ref)
    path = f"/api/requisitions/{req['id']}"
    org.ok(org.post("lead_a", path + "/decide", {"approve": True}))
    org.ok(org.post("keeper", path + "/issue-claim"))
    ids = {"ids": [ref.user("keeper"), ref.user("lead_a")]}
    url = "/api/users/handover-preview"
    assert org.post("keeper", url, ids).status_code == 403
    preview = org.ok(org.post("admin", url, ids))
    assert preview["claims"] == [req["no"]] and pending["no"] in preview["approvals"]
    org.ok(org.post("admin", "/api/dict-changes", {
        "dict_type": "LOSS_REASON", "action": "ADD", "code": "Q23", "name": "运输损坏", "reason": "新增",
    }))
    for name, roles in (("head", ["USER"]), ("b1", ["USER", "APPROVER"])):
        org.ok(org.post("admin", "/api/users/batch-roles", {"ids": [ref.user(name)], "roles": roles}))
    for name, count in (("head", 0), ("vp", 1), ("b1", 1)):
        assert sum(t["kind"] == "DICT_APPROVE" for t in org.ok(org.get(name, "/api/todos"))) == count


def test_disabling_revokes_old_login_even_when_reactivated(org, ref):
    org.login("b1")
    for active in (False, True):
        org.ok(org.post("admin", f"/api/users/{ref.user('b1')}/active", {"active": active}))
    assert org.get("b1", "/api/auth/me").status_code == 401


def test_clearance_follow_up_moves_to_new_manager(org, ref):
    make_req(org, ref)
    assert _sync("a1", 5)["blocked"] == 1
    account = next(u for u in org.ok(org.get("admin", "/api/users")) if u["username"] == "a1")
    account["manager_id"] = ref.user("lead_b")
    org.ok(org.put("admin", f"/api/users/{account['id']}", account))
    for who, count in (("lead_a", 0), ("lead_b", 1)):
        assert len(org.ok(org.get(who, "/api/todos?kind=OFFBOARD"))) == count


def test_delegate_suspended_after_team_move_and_explicit_admin_exception(org, ref):
    req = make_req(org, ref)
    span = {"agent_id": ref.user("lead_b"), "start_at": "2026-11-01T00:00:00", "end_at": "2026-11-10T00:00:00"}
    org.ok(org.post("lead_a", "/api/delegates", span))
    def tasks():
        return [t for t in org.ok(org.get("lead_b", "/api/todos")) if t["kind"] == "APPROVE"]
    assert len(tasks()) == 1
    manager = org.ok(org.get("lead_b", "/api/auth/me"))
    manager["manager_id"] = ref.user("vp")
    org.ok(org.put("admin", f"/api/users/{manager['id']}", manager))
    assert not tasks()
    assert not org.ok(org.get("lead_b", "/api/auth/me"))["delegated_by"]
    assert not org.ok(org.get("lead_a", "/api/delegates"))[0]["active"]
    decide = f"/api/requisitions/{req['id']}/decide"
    assert org.post("lead_b", decide, {"approve": True}).status_code == 403
    org.ok(org.post("admin", "/api/delegates", {**span, "principal_id": ref.user("lead_a")}))
    assert len(tasks()) == 1
    org.ok(org.post("lead_b", decide, {"approve": True}))

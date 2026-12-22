"""目录读取失败与真实空部门必须产生不同的缓存、开通和时间戳结果。"""
import asyncio
from datetime import datetime

import httpx
import pytest

from app.core import clock
from app.core.config import settings
from app.platform import wecom
from app.platform.wecom.cache import collect_depts, collect_members, expand_tags
from app.platform.wecom.client import DirectoryIncomplete, fetch_user


@pytest.fixture
def directory_api(monkeypatch):
    """按接口和目标 ID 模拟企微响应，遗漏的请求立即报错。"""
    replies = {}
    calls = []

    def respond(request):
        params = request.url.params
        path = request.url.path.removeprefix("/cgi-bin/")
        if path == "gettoken":
            return httpx.Response(200, json={"access_token": "test"})
        key = next(params[k] for k in ("agentid", "id", "department_id", "userid", "tagid") if k in params)
        calls.append((path, key))
        payload = replies[path, key]
        if isinstance(payload, int):
            payload = {"errcode": payload, "errmsg": "test error"}
        return httpx.Response(200, json=payload)

    def client():
        return wecom.WeComClient(
            "ww-test", "42", "app-test", contact_secret="contact-test",
            base="https://test.invalid", transport=httpx.MockTransport(respond),
        )

    monkeypatch.setattr(wecom.WeComClient, "_tokens", {})
    monkeypatch.setattr(wecom, "make_client", client)
    monkeypatch.setattr(settings, "wecom_sync_depts", [])
    monkeypatch.setattr(settings, "wecom_sync_tags", [])
    return replies, calls


@pytest.mark.parametrize(("path", "code", "resource"), [
    ("agent/get", 60011, "agent"),
    ("tag/get", 60011, "tag"),
    ("department/list", 60011, "department"),
    ("department/simplelist", 48002, "department"),
    ("department/get", 60003, "department"),
    ("user/list", 60011, "members"),
    ("user/simplelist", 60011, "members"),
    ("user/get", 60011, "user"),
    ("user/get", 48002, "user"),
    ("user/get", 60111, "user"),
])
def test_incomplete_directory_error(directory_api, path, code, resource):
    replies, calls = directory_api
    replies.update({
        ("department/list", "42"): 48002,
        ("department/simplelist", "42"): {"department_id": [{"id": 42}]},
        ("user/list", "42"): 48002,
        ("user/simplelist", "42"): {"userlist": [{"userid": "42"}]},
        (path, "42"): code,
    })

    async def run():
        async with wecom.make_client() as client:
            with pytest.raises(DirectoryIncomplete) as err:
                if path == "agent/get":
                    await client.agent_scope()
                elif path == "tag/get":
                    await expand_tags(client, [], [1], [42])
                elif path.startswith("department/"):
                    await collect_depts(client, [42])
                else:
                    await collect_members(client, [42], {42: {"id": 42}, 43: {"id": 43, "parentid": 42}}, [])
            assert (err.value.resource, err.value.resource_id, err.value.code) == (resource, "42", code)
            assert calls[-1] == (path, "42")
            if path == "user/get":
                # 同一接口用于单独核对已绑定账号时，删除与无权查看仍须区别处理。
                expected = "NOT_FOUND" if code == 60111 else "NO_PRIVILEGE"
                assert await fetch_user(client, "42") == (expected, None)

    asyncio.run(run())


def test_individual_member_and_malformed_lists(directory_api):
    replies, _ = directory_api
    replies["user/get", "u"] = 60011

    async def run():
        async with wecom.make_client() as client:
            with pytest.raises(DirectoryIncomplete, match="60011"):
                await collect_members(client, [], {}, ["u"])
            replies["user/get", "u"] = {"userid": "someone-else", "status": 1}
            with pytest.raises(DirectoryIncomplete):
                await collect_members(client, [], {}, ["u"])
            assert await fetch_user(client, "u") == ("INVALID", None)
            replies["agent/get", "42"] = {"allow_partys": {"partyid": [10, None]}}
            with pytest.raises(DirectoryIncomplete):
                await client.agent_scope()
            replies["tag/get", "42"] = {"userlist": [{}], "partylist": [10]}
            with pytest.raises(DirectoryIncomplete):
                await expand_tags(client, [], [], [42])
            for data in ({}, {"userlist": [{"userid": "u", "status": 1}, {}]}):
                replies["user/list", "10"] = data
                with pytest.raises(DirectoryIncomplete):
                    await collect_members(client, [10], {}, [])
            replies["user/list", "10"] = 60020
            with pytest.raises(wecom.WeComError, match="企业可信 IP") as err:
                await collect_members(client, [10], {}, [])
            assert not isinstance(err.value, DirectoryIncomplete)

    asyncio.run(run())


def test_directory_snapshot_and_recovery(org, directory_api):
    """部分拉取后失败时保留原快照，单部门恢复仅解除该部门限制，确认空列表才移除成员。"""
    replies, _ = directory_api
    base = "/api/admin/wecom"

    def get(route):
        return org.ok(org.get("admin", f"{base}/{route}"))

    def sync(**payload):
        return org.ok(org.post("admin", f"{base}/sync-contacts", payload))

    def members():
        return {m["userid"]: m for m in get("directory")["members"]}

    replies["agent/get", "42"] = {"allow_partys": {"partyid": [10, 11]}}
    for did, uid in ((10, "a"), (11, "b")):
        dept = {"id": did, "name": f"部门{did}"}
        replies["department/list", str(did)] = {"department": [dept]}
        replies["department/get", str(did)] = {"department": dept}
        replies["user/list", str(did)] = {"userlist": [{"userid": uid, "name": uid, "department": [did], "status": 1}]}
    assert sync()["members"] == 2
    first = get("directory")
    assert first["last_run_at"] and not first["directory_stale"]

    clock.set_now(datetime(2026, 11, 2, 10))
    replies["user/list", "10"] = {"userlist": [{"userid": "a", "name": "改名", "department": [10], "status": 1}]}
    replies["user/list", "11"] = 60011
    result = sync()
    assert result["directory_incomplete"] and "60011" in result["directory_error"]
    after = get("directory")
    assert after["last_run_at"] == first["last_run_at"] and after["depts"] == first["depts"]
    assert get("status")["directory_stale"]["all"]
    rows = members()
    assert rows["a"]["name"] == "a" and rows["a"]["stale"] and rows["b"]["stale"]
    blocked = org.post("admin", f"{base}/provision", {"userids": ["b"]})
    assert 400 <= blocked.status_code < 500 and "目录" in blocked.json()["detail"]

    assert sync(dept_ids=[10], include_children=False)["members"] == 1
    rows = members()
    assert rows["a"]["name"] == "改名" and not rows["a"]["stale"] and rows["b"]["stale"]
    replies["user/list", "11"] = {"userlist": []}
    assert sync()["members"] == 1
    assert set(members()) == {"a"} and not get("status")["directory_stale"]

    # 单独刷新部门树失败不改动已拉取成员。单节点同步失败则只冻结该节点。
    replies["department/list", "10"] = 60011
    assert org.post("admin", f"{base}/sync-depts").status_code == 502
    assert not members()["a"]["stale"]
    assert sync(dept_ids=[10])["directory_incomplete"]
    assert get("status")["directory_stale"]["dept_ids"] == [10]
    assert members()["a"]["stale"]
    assert sync(dept_ids=[10], include_children=False)["members"] == 1
    assert not get("status")["directory_stale"]


def test_cross_department_member_and_bound_user_check(org, directory_api):
    """单部门确认移出后保留其他部门。账号核对可以更新离职状态，但不能代替目录恢复。"""
    replies, _ = directory_api
    base = "/api/admin/wecom"

    def sync(**payload):
        return org.ok(org.post("admin", f"{base}/sync-contacts", payload))

    def directory():
        return org.ok(org.get("admin", f"{base}/directory"))

    replies["agent/get", "42"] = {"allow_partys": {"partyid": [10, 11]}}
    for did in ("10", "11"):
        replies["department/list", did] = {"department": [{"id": int(did), "name": f"部门{did}"}]}
        replies["user/list", did] = {"userlist": [{"userid": "both", "department": [int(did)], "status": 1}]}
    assert sync()["members"] == 1
    assert directory()["members"][0]["dept_ids"] == [10, 11]
    # 单个部门接口只返回自身，保留未核实的另一个部门和既有主部门。
    assert sync(dept_ids=[11])["members"] == 1
    row = directory()["members"][0]
    assert row["dept_ids"] == [10, 11] and row["main_dept_id"] == 10
    assert org.ok(org.post("admin", f"{base}/provision", {"userids": ["both"]}))["created"] == 1

    replies["user/list", "10"] = 60011
    assert sync(dept_ids=[10])["directory_incomplete"]
    assert directory()["members"][0]["dept_ids"] == [10, 11]
    replies["user/list", "10"] = {"userlist": []}
    assert sync(dept_ids=[10])["members"] == 0
    member = directory()["members"][0]
    assert member["dept_ids"] == [11] and member["main_dept_id"] == 11 and not member["stale"]

    stamp = directory()["last_run_at"]
    clock.set_now(datetime(2026, 11, 2, 10))
    replies["user/list", "11"] = 60011
    replies["user/get", "both"] = 48002
    failed = sync()
    assert failed["directory_incomplete"] and failed["skipped"] == 1 and not failed["deactivated"]
    replies["user/get", "both"] = {"userid": "both", "status": True}
    invalid = sync(only_bound_users=True)
    assert invalid["invalid_members"] and invalid["skipped"] == 1 and not invalid["deactivated"]
    replies["user/get", "both"] = {"userid": "both", "status": 2}
    assert sync(only_bound_users=True)["deactivated"] == 1
    after = directory()
    assert after["total_members"] == 0 and after["last_run_at"] == stamp
    assert after["directory_stale"]["all"]


def test_directory_rejects_unknown_status_and_preserves_last_valid_snapshot(org, directory_api):
    """缺失或无效的状态不可把已离职成员恢复为可开通，也不能部分更新同批人员。"""
    replies, _ = directory_api
    base = "/api/admin/wecom"
    replies["agent/get", "42"] = {"allow_partys": {"partyid": [10]}}
    replies["department/list", "10"] = {"department": [{"id": 10, "name": "研发"}]}
    left = {"userid": "left", "name": "组员甲一", "department": [10]}
    current = {"userid": "current", "status": 1, "department": [10]}
    replies["user/list", "10"] = {"userlist": [{**left, "status": 5}, current]}
    assert org.ok(org.post("admin", f"{base}/sync-contacts"))["members"] == 2
    clock.set_now(datetime(2026, 11, 2, 10))
    for status in ({}, {"status": 0}, {"status": True}, {"status": "unknown"}):
        replies["user/list", "10"] = {"userlist": [current, {**left, **status}]}
        result = org.ok(org.post("admin", f"{base}/sync-contacts"))
        assert result["directory_incomplete"] and not result["synced_depts"]

    directory = org.ok(org.get("admin", f"{base}/directory?include_inactive=true"))
    assert directory["total_members"] == 1 and all(m["stale"] for m in directory["members"])
    assert {m["userid"]: m["status"] for m in directory["members"]} == {"left": 5, "current": 1}
    assert not org.ok(org.get("admin", f"{base}/status"))["candidate_user_ids"]
    pick = {"username": "picked", "name": "组员甲一", "wecom_userid": "left", "directory_userid": "left"}
    assert org.post("admin", "/api/users", pick).status_code == 409
    batch = org.ok(org.post("admin", f"{base}/provision", {"userids": ["left", "current"]}))
    assert not batch["created"] and [s["code"] for s in batch["skipped_details"]] == ["inactive", "stale"]

    async def check():
        async with wecom.make_client() as client:
            replies["user/get", "left"] = left
            assert await fetch_user(client, "left") == ("INVALID", None)
            with pytest.raises(DirectoryIncomplete):
                await collect_members(client, [], {}, ["left"])

    asyncio.run(check())


def test_directory_missing_employee_no_does_not_clear_bound_account(org, directory_api):
    replies, _ = directory_api
    base = "/api/admin/wecom"
    replies["agent/get", "42"] = {"allow_partys": {"partyid": [10]}}
    replies["department/list", "10"] = {"department": [{"id": 10, "name": "研发"}]}
    member = {"userid": "worker", "name": "试验员", "status": 1, "department": [10]}
    field = {"attrs": [{"name": "工号", "value": "E01"}]}
    replies["user/list", "10"] = {"userlist": [{**member, "extattr": field}]}
    assert org.ok(org.post("admin", f"{base}/sync-contacts"))["members"] == 1
    created = org.ok(org.post("admin", f"{base}/provision", {"userids": ["worker"]}))
    assert created["users"][0]["emp_no"] == "E01"
    replies["user/list", "10"] = {"userlist": [member]}
    assert org.ok(org.post("admin", f"{base}/sync-contacts"))["checked"] == 1
    assert org.ok(org.get("admin", f"{base}/directory"))["members"][0]["emp_no"] is None
    assert org.ok(org.get("admin", "/api/users?q=E01"))[0]["emp_no"] == "E01"

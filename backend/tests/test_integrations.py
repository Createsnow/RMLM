"""外部接口：金蝶物料同步、企业微信（登录 / 通讯录 / 推送）。

金蝶与企微都不真正连接：金蝶用 httpx.MockTransport 模拟 WebAPI，企微用假客户端。
"""
import asyncio
import json
from datetime import datetime

import httpx
import pytest
from sqlalchemy import select

from app import db as dbmod
from app.core.config import APP_NAME, settings
from app.db.models import Material, Todo, User, WeComMember
from app.modules.master.services import master_sync
from app.platform import k3cloud, wecom

from .helpers import issue, make_req


# ------------------------------------------------------------------ 金蝶客户端
def _k3_transport(pages, seen):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "LoginByAppSecret" in request.url.path:
            seen["login"] = body["parameters"]
            return httpx.Response(200, json={"LoginResultType": 1, "KDSVCSessionId": "sid-1"})
        assert request.headers.get("cookie", "").find("kdservice-sessionid=sid-1") >= 0
        q = json.loads(body["parameters"][0])
        seen.setdefault("queries", []).append(q)
        return httpx.Response(200, json=pages[q["StartRow"] // q["Limit"]])
    return httpx.MockTransport(handler)


def _row(no, name, forbid="A", mid=1, modified="2026-11-20T10:00:00.123"):
    return [mid, no, name, "规格" + no, "米", "光缆（室内）", "C", forbid, modified]


def test_k3_client_pages_and_maps_rows():
    async def _run() -> None:
        seen = {}
        pages = [[_row("1000000", "单模光纤", mid=304646), _row("1000001", "室内光缆", forbid="B", mid=2)],
                 [_row("1000002", "MPO 散件", mid=3)]]
        client = k3cloud.K3Client("http://k3.test/k3cloud/", "acct", "user", "app", "secret",
                                  transport=_k3_transport(pages, seen))
        reader = k3cloud.K3CloudReader(client, use_org="100")
        try:
            # 每页 2 行，第二页不满一页即停止
            raw_rows = await client.query(
                "BD_MATERIAL", k3cloud.MATERIAL_FIELDS, k3cloud.material_filter("100", datetime(2026, 11, 1)), page_size=2)
            rows = [k3cloud.material_row(r) for r in raw_rows]
            assert [r["code"] for r in rows] == ["1000000", "1000001", "1000002"]
            assert rows[0] == {"erp_id": 304646, "code": "1000000", "name": "单模光纤", "spec": "规格1000000", "unit": "米",
                               "category": "光缆（室内）", "forbidden": False,
                               "modified_at": datetime(2026, 11, 20, 10, 0, 0, 123000)}
            assert rows[1]["forbidden"] is True
            assert seen["login"] == ["acct", "user", "app", "secret", 2052]
            f = seen["queries"][0]["FilterString"]
            assert "FDocumentStatus='C'" in f and "FUseOrgId.FNumber='100'" in f and "FModifyDate>='2026-11-01 00:00:00'" in f
            assert [q["StartRow"] for q in seen["queries"]] == [0, 2]
        finally:
            await reader.close()

    asyncio.run(_run())


def test_k3_client_reports_errors():
    async def _run() -> None:
        def handler(request):
            if "LoginByAppSecret" in request.url.path:
                return httpx.Response(200, json={"LoginResultType": 1})
            return httpx.Response(200, json=[[{"Result": {"ResponseStatus": {
                "IsSuccess": False, "MsgCode": 2, "Errors": [{"Message": "没有权限"}]}}}]])
        client = k3cloud.K3Client("http://k3.test/", "a", "u", "i", "s", transport=httpx.MockTransport(handler))
        bad = k3cloud.K3Client("http://k3.test/", "a", "u", "i", "s", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"LoginResultType": 0, "Message": "密钥错误"})))
        try:
            with pytest.raises(k3cloud.K3Error, match="没有权限"):
                await client.query("BD_MATERIAL", ["FNumber"])
            with pytest.raises(k3cloud.K3Error, match="密钥错误"):
                await bad.login()
        finally:
            await client.close()
            await bad.close()

    asyncio.run(_run())



def test_k3_client_retries_pages_and_uses_timeouts():
    async def _run() -> None:
        calls = {"query": 0, "timeouts": {}}

        def handler(request):
            kind = "login" if "LoginByAppSecret" in request.url.path else "query"
            calls["timeouts"][kind] = request.extensions["timeout"]["read"]
            if kind == "login":
                return httpx.Response(200, json={"LoginResultType": 1, "KDSVCSessionId": "sid"})
            calls["query"] += 1
            if calls["query"] <= 2:  # 前两次：一次断连、一次 502，都应重试
                if calls["query"] == 1:
                    raise httpx.ConnectError("boom", request=request)
                return httpx.Response(502)
            return httpx.Response(200, json=[["1000000"]])

        client = k3cloud.K3Client("http://k3.test/", "a", "u", "i", "s", transport=httpx.MockTransport(handler),
                                  page_retries=2, page_retry_seconds=0)
        client.login_timeout, client.query_timeout = 7, 9
        client2 = k3cloud.K3Client("http://k3.test/", "a", "u", "i", "s", transport=httpx.MockTransport(handler),
                                   page_retries=1, page_retry_seconds=0)
        try:
            assert await client.query("BD_MATERIAL", ["FNumber"]) == [{"FNumber": "1000000"}]
            assert calls["query"] == 3 and calls["timeouts"] == {"login": 7, "query": 9}

            # 重试用尽仍失败：报网络错误
            calls["query"] = -10
            with pytest.raises(k3cloud.K3NetworkError):
                await client2.query("BD_MATERIAL", ["FNumber"])
            assert calls["query"] == -8
        finally:
            await client.close()
            await client2.close()

    asyncio.run(_run())


# ------------------------------------------------------------------ 物料同步
class FakeReader:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    async def fetch_materials(self, since=None):
        self.calls.append(since)
        return self.rows


def test_material_sync_creates_updates_and_disables(org, ref, monkeypatch):
    rows = [
        {"code": "M-CABLE", "name": "室内光缆 12 芯", "spec": "G657A1", "unit": "米", "category": "光缆（室内）",
         "erp_id": 11, "forbidden": False, "modified_at": datetime(2026, 11, 20, 8, 0)},
        {"code": "M-MPO", "name": "MPO 散件", "spec": "母头", "unit": "套", "category": "散件",
         "erp_id": 12, "forbidden": True, "modified_at": datetime(2026, 11, 21, 9, 30)},
        {"code": "1000000", "name": "单模光纤", "spec": None, "unit": "米", "category": "光缆（室内）",
         "erp_id": 304646, "forbidden": False, "modified_at": datetime(2026, 11, 19, 7, 0)},
        {"code": "9999999", "name": "从没用过的禁用料", "forbidden": True, "modified_at": None},
    ]
    reader = FakeReader(rows)
    monkeypatch.setattr(master_sync, "make_reader", lambda: reader)

    assert org.post("a1", "/api/master/sync/material").status_code == 403
    st = org.ok(org.post("keeper", "/api/master/sync/material"))
    assert st["mode"] == "full" and st["created"] == 1 and st["updated"] == 2 and st["disabled"] == 1
    assert reader.calls == [None]

    async def _check_mat() -> None:
        async with dbmod.SessionLocal() as db:
            cable = await db.scalar(select(Material).where(Material.code == "M-CABLE"))
            assert (cable.name, cable.spec, cable.erp_id, cable.active) == ("室内光缆 12 芯", "G657A1", 11, True)
            assert str(cable.unit_price) == "2.5000"  # 单价不被物料档案覆盖
            assert await db.scalar(select(Material).where(Material.code == "9999999")) is None

    asyncio.run(_check_mat())

    # 停用物料：列表默认不显示，也不能再申请
    codes = [m["code"] for m in org.ok(org.get("a1", "/api/materials"))]
    assert "M-MPO" not in codes and "1000000" in codes
    assert "M-MPO" in [m["code"] for m in org.ok(org.get("a1", "/api/materials?include_inactive=true"))]
    r = org.post("a1", "/api/requisitions", {
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "验证",
        "expected_return": "2026-12-30", "items": [{"material_id": ref.material("M-MPO"), "qty": 1}]})
    assert r.status_code == 400 and "禁用" in r.json()["detail"]

    # 第二次是增量：从水位往前回退 10 分钟
    st2 = org.ok(org.post("keeper", "/api/master/sync/material"))
    assert st2["mode"] == "incremental" and reader.calls[1] == datetime(2026, 11, 21, 9, 20)
    status = org.ok(org.get("keeper", "/api/master/sync/status"))
    assert status["watermark"] == "2026-11-21T09:30:00" and status["last_result"]["mode"] == "incremental"
    assert status["configured"] is False  # 测试环境没有配置金蝶


def test_material_sync_requires_config(org):
    r = org.post("keeper", "/api/master/sync/material")
    assert r.status_code == 400 and "未配置金蝶" in r.json()["detail"]


def test_k3_reader_materials_use_keyset_pagination_and_streaming_upsert(org, monkeypatch):
    """K3CloudReader.iter_material_pages 必须采用 FMaterialId>last_id 游标分页（StartRow 恒为 0），
    且 sync_materials 流式分批 UPSERT 能正确处理跨页重复编码、保留已有单价并推进水位。"""
    import re as _re

    all_rows = [
        _row("M-CABLE", "室内光缆 24 芯", mid=10, modified="2026-11-20T08:00:00"),
        _row("MAT-KS-2", "游标料二-旧", mid=20, modified="2026-11-20T09:10:00"),
        _row("MAT-KS-2", "游标料二-新", mid=30, modified="2026-11-20T10:30:00"),
        _row("MAT-KS-1", "游标料一", mid=40, modified="2026-11-20T09:00:00"),
        _row("MAT-KS-DIS", "未用禁用料", forbid="B", mid=50, modified="2026-11-20T10:40:00"),
    ]
    seen_queries: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "LoginByAppSecret" in request.url.path:
            return httpx.Response(200, json={"LoginResultType": 1, "KDSVCSessionId": "sid-ks"})
        q = json.loads(body["parameters"][0])
        seen_queries.append(q)
        assert q["StartRow"] == 0
        assert q["OrderString"] == "FMaterialId ASC"
        m = _re.search(r"FMaterialId>(\d+)", q["FilterString"] or "")
        min_id = int(m.group(1)) if m else -1
        matched = [r for r in all_rows if r[0] > min_id][: q["Limit"]]
        return httpx.Response(200, json=matched)

    async def _run() -> dict:
        client = k3cloud.K3Client("http://k3.test/k3cloud/", "acct", "user", "app", "secret",
                                  transport=httpx.MockTransport(handler))
        reader = k3cloud.K3CloudReader(client, use_org="100")
        orig_iter = reader.iter_material_pages
        reader.iter_material_pages = lambda since=None: orig_iter(since, page_size=2)
        try:
            async with dbmod.SessionLocal() as db:
                st = await master_sync.sync_materials(db, reader=reader, commit_batches=True)
                await db.commit()
                return st
        finally:
            await reader.close()

    st = asyncio.run(_run())
    assert len(seen_queries) == 3
    assert all(q["StartRow"] == 0 for q in seen_queries)
    assert "FMaterialId>" not in seen_queries[0]["FilterString"]
    assert "FMaterialId>20" in seen_queries[1]["FilterString"]
    assert "FMaterialId>40" in seen_queries[2]["FilterString"]
    assert st["fetched"] == 5 and st["created"] == 2 and st["updated"] == 2

    async def _verify() -> None:
        async with dbmod.SessionLocal() as db:
            cable = await db.scalar(select(Material).where(Material.code == "M-CABLE"))
            assert cable.name == "室内光缆 24 芯" and str(cable.unit_price) == "2.5000"
            m2 = await db.scalar(select(Material).where(Material.code == "MAT-KS-2"))
            assert m2 is not None and m2.name == "游标料二-新" and m2.erp_id == 30
            assert await db.scalar(select(Material).where(Material.code == "MAT-KS-DIS")) is None
            status = await master_sync.status(db)
            assert status["watermark"] == "2026-11-20T10:40:00"

    asyncio.run(_verify())


# ------------------------------------------------------------------ 企业微信
class FakeWeCom:
    def __init__(self, directory=None, code_map=None):
        self.corp_id = "ww-test"
        self.agent_id = "1000002"
        self.directory = directory or {}
        self.depts = {}  # dept_id -> {"id", "name", "parentid", "order"}
        self.scope = ([], [], [])  # (userids, partyids, tagids)
        self.tags = {}  # tag_id -> (userids, partyids)
        self.errors = {}  # userid -> errcode (60111 / 60011 / ...)
        self.code_map = code_map or {}
        self.sent, self.fail = [], False
        self.todo_updates, self.todo_fail = [], False
        self.tickets = {"corp": "corp-ticket-1", "agent": "agent-ticket-1"}
        self.list_calls = 0

    async def agent_scope(self):
        return self.scope

    async def get_department(self, dept_id):
        return self.depts.get(dept_id)

    async def list_departments(self, root=None):
        self.list_calls += 1
        if not self.depts:
            return [{"id": root, "name": f"部门 {root}", "parentid": 0, "order": 0}] if root is not None else []
        if root is None:
            return list(self.depts.values())
        # 返回 root 及所有子部门
        children = {}
        for d in self.depts.values():
            children.setdefault(d["parentid"], []).append(d["id"])
        seen, stack = [], [root]
        while stack:
            cur = stack.pop(0)
            if cur in self.depts and cur not in seen:
                seen.append(cur)
                stack.extend(children.get(cur, []))
        return [self.depts[i] for i in seen]

    async def department_users(self, dept_id):
        self.list_calls += 1
        out = []
        for uid, info in self.directory.items():
            if uid in self.errors:
                continue
            depts = info.get("department") or []
            if not depts or dept_id in depts:
                out.append({"userid": uid, **info})
        return out

    async def department_ids(self, root):
        self.list_calls += 1
        return {d["id"] for d in await self.list_departments(root)}

    async def user_ids(self, depts):
        self.list_calls += 1
        return list(self.directory)

    async def tag_users(self, tag_id):
        self.list_calls += 1
        return self.tags.get(tag_id, ([], []))

    async def get_user(self, uid):
        if uid in self.errors:
            code = self.errors[uid]
            raise wecom.WeComError(f"企业微信接口错误 {code}", code)
        if uid not in self.directory:
            raise wecom.WeComError("企业微信接口错误 60111：userid not found", 60111)
        return {"userid": uid, **self.directory[uid]}

    async def user_by_code(self, code):
        if code not in self.code_map:
            raise wecom.WeComError("不是本企业成员，无法登录")
        return self.code_map[code]

    def authorize_url(self, redirect, state):
        return f"https://open.weixin.qq.com/connect/oauth2/authorize?redirect_uri={redirect}&state={state}"

    async def jsapi_ticket(self, kind="corp", refresh=False):
        return self.tickets[kind]

    async def get_todo(self, todo_id):
        return {"errcode": 0, "errmsg": "ok", "todo_id": todo_id, "status": 1}

    async def update_todo(self, todo_id, *, status=None, attendees=None):
        if self.todo_fail:
            raise wecom.WeComError("企业微信接口错误 99999：todo update failed")
        self.todo_updates.append((todo_id, status, attendees))
        return {"errcode": 0, "errmsg": "ok"}

    async def send_card(self, userids, title, desc, url, btntxt="查看"):
        if self.fail:
            raise wecom.WeComError("企业微信接口错误 81013：user invalid")
        self.sent.append((userids, title, url))

    async def close(self):
        pass


@pytest.fixture
def wx(monkeypatch):
    monkeypatch.setattr(settings, "wecom_corp_id", "ww-test")
    monkeypatch.setattr(settings, "wecom_agent_id", "1000002")
    monkeypatch.setattr(settings, "wecom_secret", "s")
    monkeypatch.setattr(settings, "wecom_sync_depts", [])
    monkeypatch.setattr(settings, "wecom_sync_tags", [])
    monkeypatch.setattr(settings, "wecom_emp_no_attr", "")
    monkeypatch.setattr(settings, "public_url", "https://rmlm.example.com")
    fake = FakeWeCom()
    monkeypatch.setattr(wecom, "make_client", lambda: fake)
    return fake


def _person(name, status=1, leader=None, position="", dept=None, emp_no=None, email=None):
    d = {"name": name, "status": status, "position": position, "direct_leader": [leader] if leader else []}
    if dept is not None:
        d["department"] = dept if isinstance(dept, list) else [dept]
        d["main_department"] = d["department"][0]
    if emp_no is not None:
        d["extattr"] = {"attrs": [{"type": 0, "name": "工号", "text": {"value": emp_no}}]}
    if email is not None:
        d["biz_mail"] = email
    return d


def test_wecom_contact_sync(org, ref, wx):
    """可见范围为空时仅核对已填企微 UserID 的系统账号，更新姓名/岗位/工号/上级与离职状态，绝不自动建号。"""
    uids = {k: ref.user(k) for k in ("lead_a", "a1", "a2", "b1", "lead_b", "head")}

    async def _bind_initial() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, uids["lead_a"])).wecom_userid = "zhang.lead"
            (await db.get(User, uids["a1"])).wecom_userid = "li.a1"
            (await db.get(User, uids["a2"])).wecom_userid = "out.scope"
            (await db.get(User, uids["b1"])).wecom_userid = "b1.quit"
            (await db.get(User, uids["lead_b"])).wecom_userid = "deleted.mgr"
            await db.commit()

    asyncio.run(_bind_initial())

    wx.directory = {
        "zhang.lead": _person("组长甲", leader="outside.boss", position="工艺开发工程师", emp_no="ADT001"),
        "li.a1": _person("组员甲一", leader="zhang.lead", position="助理工艺工程师", emp_no="ADT002"),
        "new.guy": _person("新同事", leader="zhang.lead"),
        "b1.quit": _person("组员乙一", status=5),
    }
    wx.errors["out.scope"] = 60011  # 无权读取：仅告警跳过，不误判离职
    # deleted.mgr 不在 directory：get_user 抛 60111（账号在企微已删除），触发离职停用

    st = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts"))
    assert wx.list_calls == 0 and st["scope_empty"] is True
    assert st["checked"] == 5 and st["bound"] == 0 and st["deactivated"] == 2 and st["skipped"] == 1
    assert any("a2" in x for x in st["out_of_scope"])

    async def _verify_first() -> None:
        async with dbmod.SessionLocal() as db:
            async def get(wid):
                return await db.scalar(select(User).where(User.wecom_userid == wid))

            lead, a1, a2 = await get("zhang.lead"), await get("li.a1"), await get("out.scope")
            assert await get("new.guy") is None  # 绝不自动给未开通人员建号
            assert lead.username == "lead_a" and lead.title == "工艺开发工程师" and lead.emp_no == "ADT001"
            assert lead.manager_id == uids["head"]  # outside.boss 不在系统白名单，保留原上级
            assert a1.username == "a1" and a1.manager_id == lead.id and a1.emp_no == "ADT002"
            assert a2.active is True  # 60011 不误停用
            assert (await get("b1.quit")).active is False  # status=5 离职停用
            assert (await get("deleted.mgr")).active is False  # 60111 账号删除停用
            warn = await db.scalar(select(Todo).where(Todo.kind == "SYNC_FAIL", Todo.ref_type == "job", Todo.ref_id == 2))
            assert warn is not None and warn.state == "OPEN"

    asyncio.run(_verify_first())

    # a2 恢复可见范围后，无权读取的提醒自动关闭；a1 名下有结存时在企微离职：不停用，派待办给直属上级
    wx.errors.pop("out.scope")
    wx.directory["out.scope"] = _person("组员甲二", leader="zhang.lead")
    issue(org, ref, who="a1", qty=5)
    wx.directory["li.a1"]["status"] = 5
    st = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts"))
    assert st["blocked"] == 1 and st["deactivated"] == 0 and st["skipped"] == 0

    async def _verify_second() -> None:
        async with dbmod.SessionLocal() as db:
            t = await db.scalar(select(Todo).where(Todo.kind == "OFFBOARD"))
            assert t.user_id == uids["lead_a"] and "1 行未清零" in t.title
            warn = await db.scalar(select(Todo).where(Todo.kind == "SYNC_FAIL", Todo.ref_type == "job", Todo.ref_id == 2))
            assert warn.state == "DONE"

    asyncio.run(_verify_second())
    assert org.ok(org.get("admin", "/api/admin/wecom/status"))["last_result"]["blocked"] == 1


def test_wecom_whitelist_bind_no_auto_create(org, ref, wx, monkeypatch):
    """配置白名单后同名仅作候选。确认绑定后，下次核对才按 UserID 同步资料和上级。"""
    monkeypatch.setattr(settings, "wecom_sync_depts", [2])
    monkeypatch.setattr(settings, "wecom_sync_tags", [10])
    wx.tags = {10: (["li.a1"], [])}
    wx.directory = {
        "zhang.lead": _person("组长甲", position="工艺开发工程师", dept=2),
        "li.a1": _person("组员甲一", leader="zhang.lead", dept=2),
        "dup.1": _person("组员甲二", dept=2),
        "dup.2": _person("组员甲二", dept=2),  # 企微里存在同名两人：不误绑
        "new.guy": _person("新同事", leader="zhang.lead", dept=2),
    }
    st = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts"))
    assert st["bound"] == 0 and st["checked"] == 0 and st["members"] == 5
    ids = org.ok(org.get("admin", "/api/admin/wecom/status"))["candidate_user_ids"]
    assert set(ids) == {ref.user(k) for k in ("lead_a", "a1", "a2")}
    for who, uid in (("lead_a", "zhang.lead"), ("a1", "li.a1")):
        data = {"user_id": ref.user(who), "userid": uid, "name": wx.directory[uid]["name"],
                "username": who, "local_emp_no": None, "member_emp_no": None}
        url = "/api/admin/wecom/confirm-binding"
        assert org.post("a2", url, data).status_code == 403
        assert org.ok(org.post("admin", url, data))["userid"] == uid
        assert org.post("admin", url, data).status_code == 409
    st = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts", {"only_bound_users": True}))
    assert st["checked"] == 2 and st["bound"] == 0
    lead_a_id, a1_id, a2_id = ref.user("lead_a"), ref.user("a1"), ref.user("a2")

    async def _verify_wl() -> None:
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, lead_a_id)).wecom_userid == "zhang.lead"
            assert (await db.get(User, a1_id)).wecom_userid == "li.a1"
            assert (await db.get(User, a1_id)).manager_id == lead_a_id
            assert (await db.get(User, a2_id)).wecom_userid is None  # 重名跳过
            assert await db.scalar(select(User).where(User.wecom_userid == "new.guy")) is None  # 绝不自动建号
            assert await db.get(WeComMember, "new.guy") is not None  # 已入目录缓存，供管理员点选开通

    asyncio.run(_verify_wl())


def test_wecom_identity_conflict_partial_and_stale_confirmation(org, ref, wx):
    """完整、局部两条路径均不得按同名写回。资料在确认前变化时，旧页面不能提交。"""
    uid = ref.user("a1")
    wx.scope = ([], [10, 20], [])
    wx.depts = {d: {"id": d, "name": str(d), "parentid": 0} for d in (10, 20)}
    wx.directory = {
        "rd17": _person("组员甲一", dept=10, emp_no="RD017"),
        "qa52": _person("组员甲一", dept=20, emp_no="QA052"),
    }

    async def seed():
        async with dbmod.SessionLocal() as db:
            u = await db.get(User, uid)
            u.emp_no, u.roles = "RD017", "APPROVER,USER"
            await db.commit()

    asyncio.run(seed())
    path = "/api/admin/wecom/sync-contacts"
    for payload in ({}, {"dept_ids": [20], "include_children": False}, {"dept_ids": [10]}):
        result = org.ok(org.post("admin", path, payload))
        assert result["bound"] == result["checked"] == 0
    u = next(row for row in org.ok(org.get("admin", "/api/users")) if row["id"] == uid)
    assert u["emp_no"] == "RD017" and not u["wecom_userid"] and "APPROVER" in u["roles"]
    confirm = "/api/admin/wecom/confirm-binding"
    data = {"user_id": uid, "username": "a1", "name": u["name"], "local_emp_no": "RD017",
            "member_emp_no": "QA052", "userid": "qa52"}
    assert org.post("admin", confirm, data).status_code == 409
    data.update(userid="rd17", member_emp_no="RD017")
    wx.directory["rd17"] = _person("组员甲一", dept=10, emp_no="RD099")
    org.ok(org.post("admin", path))
    assert org.post("admin", confirm, data).status_code == 409
    wx.directory["rd17"] = _person("组员甲一", dept=10, emp_no="RD017")
    org.ok(org.post("admin", path))
    assert org.ok(org.post("admin", confirm, data))["userid"] == "rd17"


def test_wecom_manager_change_requires_verified_status(org, ref, wx):
    """仅上级变化独立计数。未核实的上级不自动接收改派。"""
    ids = {name: ref.user(name) for name in ("a1", "lead_a", "lead_b")}

    async def seed():
        async with dbmod.SessionLocal() as db:
            for name in ("a1", "lead_b"):
                (await db.get(User, ids[name])).wecom_userid = name
            await db.commit()

    asyncio.run(seed())
    wx.directory = {"a1": _person("组员甲一", leader="lead_b", dept=10), "lead_b": _person("组长乙", dept=20)}
    wx.depts = {10: {"id": 10, "name": "研发", "parentid": 0}}
    wx.errors["lead_b"] = 60011
    path = "/api/admin/wecom/sync-contacts"
    for body in ({"dept_ids": [10]}, {"only_bound_users": True}):
        result = org.ok(org.post("admin", path, body))
        assert result["manager_set"] == 0 and result["changes"][0]["manager_pending"] == "组长乙"
    wx.errors.clear()
    result = org.ok(org.post("admin", path, {"dept_ids": [10]}))
    assert result["manager_set"] == 1 and result["updated"] == 0 and result["checked"] == 1
    assert result["changes"][0]["old_manager"] == "组长甲"
    assert result["changes"][0]["new_manager"] == "组长乙"
    assert org.ok(org.get("admin", "/api/admin/wecom/status"))["last_result"] == result
    wx.directory["lead_b"]["direct_leader"] = ["a1"]
    cycle = org.ok(org.post("admin", path, {"only_bound_users": True}))
    assert cycle["manager_set"] == 0 and cycle["changes"][0]["cycle"]
    wx.directory["a1"]["status"] = 0
    invalid = org.ok(org.post("admin", path, {"only_bound_users": True}))
    assert invalid["skipped"] == 1 and invalid["invalid_members"] == ["组员甲一(a1)"]
    assert invalid["deactivated"] == 0 and invalid["manager_set"] == 0


def test_wecom_recheck_scope_before_read(org, wx):
    base = "/api/admin/wecom"
    old = org.ok(org.get("admin", base + "/status"))["scope"]["revision"]
    current = org.ok(org.put("admin", base + "/sync-scope", {"dept_ids": [10]}))
    assert old != current["revision"]
    result = org.post("admin", base + "/sync-contacts", {"scope_revision": old, "force": True})
    assert result.status_code == 409 and "范围已变更" in result.text
    assert wx.list_calls == 0


def test_wecom_directory_sync_and_provision(org, ref, wx):
    """融合方案完整流程：自动读应用可见范围→缓存部门树与工号→目录查询→先下属后上级自动回连→批量同批开通自动关联上级。"""
    wx.scope = ([], [10], [])
    wx.depts = {
        10: {"id": 10, "name": "研发中心", "parentid": 1, "order": 100},
        11: {"id": 11, "name": "工艺组", "parentid": 10, "order": 50},
        12: {"id": 12, "name": "测试组", "parentid": 10, "order": 40},
    }
    wx.directory = {
        "WX001": _person("余振龙", position="工程高级经理", dept=10, emp_no="E001", email="yzl@adt.com"),
        "WX002": _person("卢敏", position="助理工艺工程师", leader="WX001", dept=11, emp_no="E002"),
        "WX003": _person("唐基青", position="样品主管", leader="WX001", dept=12, emp_no="E003"),
        "WX004": _person("韩微", position="测试工程师", leader="WX003", dept=12, emp_no="E004"),
        "WX005": _person("已离职员工", status=5, dept=12, emp_no="E005"),
    }

    st = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts"))
    assert st["depts"] == 3 and st["members"] == 5 and st["scope_empty"] is False
    async def _check_dir_cache() -> None:
        async with dbmod.SessionLocal() as db:
            assert await db.scalar(select(User).where(User.wecom_userid == "WX001")) is None  # 绝不自动建系统账号
            depts_by_id = {d.id: d for d in await wecom.load_depts_cache(db)}
            assert depts_by_id[11].name == "工艺组"
            assert (await db.get(WeComMember, "WX002")).emp_no == "E002"

    asyncio.run(_check_dir_cache())

    ws = org.ok(org.get("admin", "/api/admin/wecom/status"))
    assert ws["dept_count"] == 3 and ws["member_count"] == 4 and ws["unbound_count"] == 4

    # 1. 目录查询：部门树统计（含已开通/待开通计数）、子部门筛选、工号/姓名搜索、默认账号推荐
    d = org.ok(org.get("admin", "/api/admin/wecom/directory"))
    assert d["total_members"] == 4 and d["bound_total"] == 0 and d["unbound_total"] == 4
    dept_map = {x["id"]: x for x in d["depts"]}
    assert dept_map[10]["member_count"] == 4 and dept_map[10]["bound_count"] == 0
    assert dept_map[11]["member_count"] == 1 and dept_map[12]["member_count"] == 2
    assert len(org.ok(org.get("admin", "/api/admin/wecom/directory?dept_id=12"))["members"]) == 2
    hit = org.ok(org.get("admin", "/api/admin/wecom/directory?q=E002"))["members"]
    assert len(hit) == 1 and hit[0]["userid"] == "WX002" and hit[0]["suggested_username"] == "E002"
    assert hit[0]["direct_leader_name"] == "余振龙" and hit[0]["direct_leader_user_id"] is None

    # 2. 先开通下属（WX002），再开通直属上级（WX001）→ 自动回连直属上级
    u2 = org.ok(org.post("admin", "/api/users", {
        "username": "E002", "name": "卢敏", "emp_no": "E002", "title": "助理工艺工程师",
        "wecom_userid": "WX002", "roles": ["USER"],
    }))
    assert u2["manager_id"] is None
    u1 = org.ok(org.post("admin", "/api/users", {
        "username": "E001", "name": "余振龙", "emp_no": "E001", "title": "工程高级经理",
        "wecom_userid": "WX001", "roles": ["USER", "APPROVER"],
    }))
    async def _check_mgr() -> None:
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, u2["id"])).manager_id == u1["id"]

    asyncio.run(_check_mgr())

    # 3. 批量同批开通 WX003（上级是 WX001）与 WX004（上级是同批的 WX003）→ 一次性全部连好上下级，且各人初始密码为 adt#+各自工号
    batch = org.ok(org.post("admin", "/api/admin/wecom/provision", {
        "userids": ["WX003", "WX004", "WX002", "WX005"],  # WX002 已开通、WX005 已离职均自动跳过
        "roles": ["USER", "KEEPER"],
    }))
    assert batch["created"] == 2 and batch["skipped"] == 2
    assert batch["initial_password"] == "adt#+工号"
    by_u = {u["username"]: u for u in batch["users"]}
    assert by_u["E003"]["manager_id"] == u1["id"]
    assert by_u["E004"]["manager_id"] == by_u["E003"]["id"]
    assert "KEEPER" in by_u["E003"]["roles"]
    assert org.c.post("/api/auth/login", json={"username": "E003", "password": "adt#E003"}).status_code == 200
    assert org.c.post("/api/auth/login", json={"username": "E004", "password": "adt#E004"}).status_code == 200
    assert org.c.post("/api/auth/login", json={"username": "E002", "password": "adt#E002"}).status_code == 200

    d2 = org.ok(org.get("admin", "/api/admin/wecom/directory"))
    assert d2["bound_total"] == 4 and d2["unbound_total"] == 0
    dept_map2 = {x["id"]: x for x in d2["depts"]}
    assert dept_map2[10]["bound_count"] == 4 and dept_map2[12]["bound_count"] == 2

    ws2 = org.ok(org.get("admin", "/api/admin/wecom/status"))
    assert ws2["unbound_count"] == 0


def test_wecom_extract_emp_no(monkeypatch):
    monkeypatch.setattr(settings, "wecom_emp_no_attr", "")
    assert wecom.extract_emp_no({"extattr": {"attrs": [
        {"type": 1, "name": "主页", "web": {"url": "https://a.test", "title": "t"}},
        {"type": 0, "name": "工号", "text": {"value": " ADT-098 "}},
    ]}}) == "ADT-098"
    assert wecom.extract_emp_no({"extattr": {"attrs": [
        {"type": 0, "name": "员工工号", "value": "10086"},
    ]}}) == "10086"
    monkeypatch.setattr(settings, "wecom_emp_no_attr", "厂牌号")
    assert wecom.extract_emp_no({"extattr": {"attrs": [
        {"type": 0, "name": "厂牌号", "text": {"value": "C777"}},
    ]}}) == "C777"
    assert wecom.extract_emp_no({}) is None


def _wx_api(calls, contact_secret="contact-s", list_id_error=None,
            agent_scope=None, dept_list_48002=False, user_list_48002=False):
    """模拟企微通讯录接口。和真实规则一致：user/list_id 只认通讯录同步 Secret，应用 Secret 调用返回 48002。"""
    members = {2: ["zhang", "li"], 3: ["li", "wang"], 9: ["outsider"]}  # li 同时在两个部门；9 不在同步范围
    dept_names = {2: "工艺组", 3: "测试组", 9: "其他部"}
    tags = {10: (["wang"], [2])}
    names = {"zhang": "组长甲", "li": "企微li", "wang": "企微wang"}

    def _user_obj(uid, dept=None):
        return {"userid": uid, "name": names.get(uid, "企微" + uid), "position": "高级工程师",
                "status": 1, "department": [dept] if dept else [2],
                "extattr": {"attrs": [{"type": 0, "name": "工号", "text": {"value": "NO-" + uid}}]}}

    def handler(request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, dict(request.url.params)
        calls.append(path.removeprefix("/cgi-bin/"))
        if path.endswith("/gettoken"):
            return httpx.Response(200, json={"errcode": 0, "access_token": "tok-" + q["corpsecret"], "expires_in": 7200})
        secret = q["access_token"].removeprefix("tok-")
        if path.endswith("/agent/get"):
            u, p, t = agent_scope or ([], [], [])
            return httpx.Response(200, json={
                "errcode": 0,
                "allow_userinfos": {"user": [{"userid": x} for x in u]},
                "allow_partys": {"partyid": p},
                "allow_tags": {"tagid": t},
            })
        if path.endswith("/department/list"):
            if dept_list_48002:
                return httpx.Response(200, json={"errcode": 48002, "errmsg": "api forbidden"})
            rid = int(q["id"]) if "id" in q else 2
            return httpx.Response(200, json={"errcode": 0, "department": [
                {"id": rid, "name": dept_names.get(rid, f"部门{rid}"), "parentid": 1, "order": 10}
            ]})
        if path.endswith("/department/get"):
            rid = int(q["id"])
            return httpx.Response(200, json={"errcode": 0, "department": {
                "id": rid, "name": dept_names.get(rid, f"部门{rid}"), "parentid": 1, "order": 10
            }})
        if path.endswith("/department/simplelist"):
            rid = int(q["id"])
            return httpx.Response(200, json={"errcode": 0, "department_id": [{"id": rid, "parentid": 1, "order": 10}]})
        if path.endswith("/tag/get"):
            u, p = tags.get(int(q["tagid"]), ([], []))
            return httpx.Response(200, json={"errcode": 0, "userlist": [{"userid": x} for x in u], "partylist": p})
        if path.endswith("/user/list_id"):
            if list_id_error:
                return httpx.Response(200, json={"errcode": list_id_error, "errmsg": "not allow to access from your ip"})
            if secret != contact_secret:
                return httpx.Response(200, json={"errcode": 48002, "errmsg": "api forbidden"})
            rows = [{"userid": u, "department": d} for d, us in members.items() for u in us]
            if not json.loads(request.content).get("cursor"):
                return httpx.Response(200, json={"errcode": 0, "dept_user": rows[:3], "next_cursor": "page2"})
            return httpx.Response(200, json={"errcode": 0, "dept_user": rows[3:]})
        if path.endswith("/user/list"):
            if user_list_48002:
                return httpx.Response(200, json={"errcode": 48002, "errmsg": "api forbidden"})
            did = int(q["department_id"])
            return httpx.Response(200, json={"errcode": 0, "userlist": [_user_obj(u, did) for u in members.get(did, [])]})
        if path.endswith("/user/simplelist"):
            users = members.get(int(q["department_id"]), [])
            return httpx.Response(200, json={"errcode": 0, "userlist": [{"userid": u, "name": u} for u in users]})
        if path.endswith("/user/get"):
            return httpx.Response(200, json={"errcode": 0, **_user_obj(q["userid"])})
        if path.endswith("/get_jsapi_ticket"):
            return httpx.Response(200, json={"errcode": 0, "ticket": "corp-tk-" + secret, "expires_in": 7200})
        if path.endswith("/ticket/get"):
            return httpx.Response(200, json={"errcode": 0, "ticket": "agent-tk-" + q.get("type", ""), "expires_in": 7200})
        if path.endswith("/todo/get"):
            body = json.loads(request.content)
            return httpx.Response(200, json={"errcode": 0, "errmsg": "ok", "content": "测试待办", "status": 1, "todo_id": body["todo_id"]})
        if path.endswith("/todo/update"):
            return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
        raise AssertionError(f"未模拟的接口 {path}")
    return httpx.MockTransport(handler)


@pytest.fixture
def wx_client(monkeypatch):
    monkeypatch.setattr(wecom.WeComClient, "_tokens", {})
    monkeypatch.setattr(wecom.WeComClient, "_tickets", {})
    monkeypatch.setattr(settings, "wecom_contact_secret", "")
    monkeypatch.setattr(settings, "wecom_sync_depts", [])
    monkeypatch.setattr(settings, "wecom_sync_tags", [])
    monkeypatch.setattr(settings, "wecom_emp_no_attr", "")

    def make(calls, contact_secret="", **kw):
        return wecom.WeComClient("ww-test", "1000002", "app-s", contact_secret=contact_secret,
                                 transport=_wx_api(calls, **kw))
    return make


def test_wecom_user_ids_app_secret_lists_by_department(wx_client):
    """没配通讯录同步 Secret：不调 list_id（必定 48002），逐个部门取成员并去重。"""
    calls = []

    async def _run() -> None:
        c = wx_client(calls)
        try:
            assert await c.user_ids({2, 3}) == ["zhang", "li", "wang"]
        finally:
            await c.close()

    asyncio.run(_run())
    assert "user/list_id" not in calls and calls.count("user/simplelist") == 2


def test_wecom_user_ids_contact_secret_uses_list_id(wx_client):
    calls = []

    async def _run() -> None:
        c = wx_client(calls, contact_secret="contact-s")
        try:
            assert await c.user_ids({2, 3}) == ["zhang", "li", "wang"]
        finally:
            await c.close()

    asyncio.run(_run())
    assert calls.count("user/list_id") == 2 and "user/simplelist" not in calls  # 两页游标


def test_wecom_user_ids_falls_back_on_48002(wx_client):
    """WECOM_CONTACT_SECRET 填成了某个应用的 Secret：list_id 返回 48002，退回逐个部门获取。"""
    calls = []

    async def _run() -> None:
        c = wx_client(calls, contact_secret="other-app-s")
        try:
            assert await c.user_ids({2, 3}) == ["zhang", "li", "wang"]
        finally:
            await c.close()

    asyncio.run(_run())
    assert calls.count("user/list_id") == 1 and calls.count("user/simplelist") == 2


def test_wecom_user_ids_other_errors_not_swallowed(wx_client):
    calls = []

    async def _run() -> None:
        c = wx_client(calls, contact_secret="contact-s", list_id_error=60020)
        try:
            with pytest.raises(wecom.WeComError) as e:
                await c.user_ids({2, 3})
            assert e.value.code == 60020 and "企业可信 IP" in str(e.value) and "user/simplelist" not in calls
        finally:
            await c.close()

    asyncio.run(_run())


def test_wecom_client_ignores_env_proxy(monkeypatch):
    """企微客户端不读取系统/环境变量 HTTP_PROXY，避免请求经代理节点出口触发 60020。"""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")

    async def _run() -> None:
        c = wecom.WeComClient("ww-test", "1000002", "app-s")
        try:
            assert c.http._trust_env is False
            assert c.http._mounts == {}
        finally:
            await c.close()

    asyncio.run(_run())


def test_wecom_tag_users(wx_client):
    calls = []

    async def _run() -> None:
        c = wx_client(calls)
        try:
            assert await c.tag_users(10) == (["wang"], [2])
        finally:
            await c.close()

    asyncio.run(_run())
    assert "tag/get" in calls


def test_wecom_list_fallbacks_on_48002(wx_client):
    """department/list 或 user/list 返回 48002 时，自动退回 simplelist + 详情接口。"""
    calls = []

    async def _run() -> None:
        c = wx_client(calls, dept_list_48002=True, user_list_48002=True)
        try:
            depts = await c.list_departments(2)
            assert depts == [{"id": 2, "name": "工艺组", "parentid": 1, "order": 10}]
            assert "department/simplelist" in calls and "department/get" in calls
            users = await c.department_users(2)
            assert [u["userid"] for u in users] == ["zhang", "li"]
            assert "user/simplelist" in calls and "user/get" in calls
        finally:
            await c.close()

    asyncio.run(_run())


def test_wecom_sync_with_app_secret_only(org, ref, wx_client, monkeypatch):
    """只配应用 Secret：按应用可见范围同步目录缓存，仅维护已有绑定，绝不给部门里的陌生人建号。"""
    a1_id = ref.user("a1")
    calls = []

    async def _run():
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_id)).wecom_userid = "li"
            await db.commit()
        cli = wx_client(calls, agent_scope=([], [2], []))
        try:
            async with dbmod.SessionLocal() as db:
                st = await wecom.sync_contacts(db, cli)
                await db.commit()
                bound_ids = set((await db.scalars(select(User.wecom_userid).where(User.wecom_userid.is_not(None)))).all())
                cached_depts = await wecom.load_depts_cache(db)
                cached_members = {m.userid: m for m in (await db.scalars(select(WeComMember))).all()}
                return st, bound_ids, cached_depts, cached_members
        finally:
            await cli.close()

    st, bound_ids, cached_depts, cached_members = asyncio.run(_run())
    assert st["depts"] == 1 and st["members"] == 2 and st["bound"] == 0 and st["checked"] == 1
    assert bound_ids == {"li"}
    assert len(cached_depts) == 1 and cached_depts[0].name == "工艺组"
    assert cached_members["zhang"].emp_no == "NO-zhang"
    assert "agent/get" in calls and "department/list" in calls and "user/list" in calls and "user/list_id" not in calls


def test_wecom_login(org, ref, wx):
    assert org.c.get("/api/auth/config").json() == {"wecom": True, "wms": False}
    u = org.c.get("/api/auth/wecom/url", params={"next": "/m/req/5"}).json()
    assert "redirect_uri=https://rmlm.example.com/login?next=/m/req/5" in u["url"] and u["state"]
    wx.code_map = {"c-ok": "li.a1", "c-unbound": "nobody"}
    r = org.c.post("/api/auth/wecom", json={"code": "c-ok"})
    assert r.status_code == 401 and f"尚未开通{APP_NAME}" in r.json()["detail"]
    a1_id = ref.user("a1")

    async def _bind_a1() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_id)).wecom_userid = "li.a1"
            await db.commit()

    asyncio.run(_bind_a1())
    r = org.c.post("/api/auth/wecom", json={"code": "c-ok"})
    assert r.status_code == 200 and r.json()["user"]["username"] == "a1"
    assert org.c.post("/api/auth/wecom", json={"code": "c-bad"}).status_code == 401


def test_wecom_push_outbox(org, ref, wx):
    """混合兜底：普通浏览器（非企微 UA）提交待办自动兜底推送企微消息卡片；纯通知类（NOTICE）同样走消息卡片；失败重试 3 次后放弃。"""
    lead_a_id, a1_id = ref.user("lead_a"), ref.user("a1")

    async def _bind_users() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, lead_a_id)).wecom_userid = "zhang.lead"
            (await db.get(User, a1_id)).wecom_userid = "li.a1"
            await db.commit()

    asyncio.run(_bind_users())
    # 普通浏览器提交：无 X-WeCom-Todos 响应头，自动兜底排入企微消息卡片推送
    resp = org.post("a1", "/api/requisitions", {
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "光学验证",
        "expected_return": "2026-11-30", "items": [{"material_id": ref.material("M-CABLE"), "qty": 10}],
    })
    req = org.ok(resp)
    assert not resp.headers.get("X-WeCom-Todos")

    async def _push1() -> None:
        async with dbmod.SessionLocal() as db:
            t = await db.scalar(select(Todo).where(Todo.kind == "APPROVE", Todo.ref_id == req["id"]))
            assert t.is_notice is False and t.push_state == "PENDING"
            assert await wecom.push_pending(db) == {"sent": 1, "failed": 0}
            await db.commit()
            assert wx.sent == [(["zhang.lead"], t.title, f"https://rmlm.example.com/m/req/{req['id']}")]
            assert (await db.get(Todo, t.id)).push_state == "SENT"

    asyncio.run(_push1())

    # 审核驳回产生纯通知（NOTICE）：继续走企微自建应用文本卡片推送
    wx.sent.clear()
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": False, "note": "数量过多"}))

    async def _push2() -> None:
        async with dbmod.SessionLocal() as db:
            notice = await db.scalar(select(Todo).where(Todo.kind == "NOTICE", Todo.ref_id == req["id"]))
            assert notice is not None and notice.is_notice is True and notice.push_state == "PENDING"
            assert await wecom.push_pending(db) == {"sent": 1, "failed": 0}
            await db.commit()
            assert wx.sent == [(["li.a1"], notice.title, f"https://rmlm.example.com/m/req/{req['id']}")]
            assert (await db.get(Todo, notice.id)).push_state == "SENT"

    asyncio.run(_push2())

    # 发送失败重试 3 次后放弃，站内待办不受影响
    req2 = make_req(org, ref, who="a1", qty=3)
    wx.fail = True
    lead_a_id = ref.user("lead_a")

    async def _push_fail() -> None:
        async with dbmod.SessionLocal() as db:
            for _ in range(3):
                await wecom.push_pending(db)
            await db.commit()
            t2 = (await db.scalars(select(Todo).where(
                Todo.kind == "APPROVE", Todo.ref_id == req2["id"], Todo.user_id == lead_a_id,
            ).order_by(Todo.id.desc()))).first()
            assert (t2.push_state, t2.push_tries, t2.state) == ("FAIL", 3, "OPEN")

    asyncio.run(_push_fail())


def _enable_native_todo_popup(org) -> None:
    st = org.ok(org.get("admin", "/api/wecom/card-policy"))
    pol = st["policy"]
    pol["realtime_todos"]["auto_native_todo_popup"] = True
    org.ok(org.put("admin", "/api/wecom/card-policy", {"recon": st["recon"]["config"], "policy": pol}))


def test_wecom_default_silent_card_without_popup(org, ref, wx):
    """默认策略（auto_native_todo_popup=False）：在企微客户端提交与审核均不弹原生待办框，直接静默排入应用消息卡片队列。"""
    lead_a_id, keeper_id = ref.user("lead_a"), ref.user("keeper")

    async def _bind_silent() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, lead_a_id)).wecom_userid = "zhang.lead"
            (await db.get(User, keeper_id)).wecom_userid = "chen.keeper"
            await db.commit()

    asyncio.run(_bind_silent())

    wx_headers = lambda who: {**org._h(who), "User-Agent": "Mozilla/5.0 wxwork/5.0.9"}  # noqa: E731

    # 1. 企微内提交申请：无 X-WeCom-Todos 响应头（不弹窗），直属上级待办直接进入消息卡片推送队列
    resp = org.c.post("/api/requisitions", headers=wx_headers("a1"), json={
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "默认静默发卡",
        "expected_return": "2026-11-30", "items": [{"material_id": ref.material("M-CABLE"), "qty": 3}],
    })
    req = org.ok(resp)
    assert not resp.headers.get("X-WeCom-Todos")

    async def _push_one() -> None:
        async with dbmod.SessionLocal() as db:
            assert await wecom.push_pending(db) == {"sent": 1, "failed": 0}
            await db.commit()

    asyncio.run(_push_one())
    assert any(u == ["zhang.lead"] and f"/m/req/{req['id']}" in url for u, _, url in wx.sent)
    wx.sent.clear()

    # 2. 企微内审核通过：同样无 X-WeCom-Todos 响应头（零弹窗），领料专员直接收到可点击的应用消息卡片
    dec = org.c.post(f"/api/requisitions/{req['id']}/decide", headers=wx_headers("lead_a"), json={"approve": True})
    org.ok(dec)
    assert not dec.headers.get("X-WeCom-Todos")
    asyncio.run(_push_one())
    assert any(u == ["chen.keeper"] and "待开单" in title for u, title, _ in wx.sent)


def test_wecom_native_todo_lifecycle(org, ref, wx):
    """开启企微原生待办自动弹窗后完整闭环：UA 含 wxwork → 不发消息卡片、响应头透出待办 ID → 草稿聚合（含代理人） → 绑定 todoId → 审核办结自动调 todo/update 销项；取消/失败走 fallback 兜底发卡片。"""
    import hashlib
    from app.db.models import Delegate

    _enable_native_todo_popup(org)
    lead_a_id, lead_b_id, keeper_id = ref.user("lead_a"), ref.user("lead_b"), ref.user("keeper")

    async def _setup_native() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, lead_a_id)).wecom_userid = "zhang.lead"
            (await db.get(User, lead_b_id)).wecom_userid = "wang.lead"
            (await db.get(User, keeper_id)).wecom_userid = "chen.keeper"
            db.add(Delegate(
                principal_id=lead_a_id,
                agent_id=lead_b_id,
                start_at=datetime(2026, 11, 1, 0, 0),
                end_at=datetime(2026, 11, 10, 0, 0),
            ))
            await db.commit()

    asyncio.run(_setup_native())

    wx_headers = lambda who: {**org._h(who), "User-Agent": "Mozilla/5.0 wxwork/5.0.9"}  # noqa: E731

    # 1. 企微客户端内提交领料申请：不发自建应用消息，响应头 X-WeCom-Todos 包含审核人与代理人的待办 ID
    resp = org.c.post("/api/requisitions", headers=wx_headers("a1"), json={
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "光学验证",
        "expected_return": "2026-11-30", "items": [{"material_id": ref.material("M-CABLE"), "qty": 10}],
    })
    req = org.ok(resp)
    hdr = resp.headers.get("X-WeCom-Todos", "")
    created_ids = [int(x) for x in hdr.split(",") if x.strip()]
    assert len(created_ids) == 2

    async def _check_created_none() -> None:
        async with dbmod.SessionLocal() as db:
            for tid in created_ids:
                assert (await db.get(Todo, tid)).push_state is None

    asyncio.run(_check_created_none())

    # 2. 申请人拉取草稿：同一审核事项自动合并为 1 条待办草稿，参与人含直属上级与代理人；文案不放点不开的裸 URL
    dres = org.ok(org.get("a1", f"/api/wecom/todos/drafts?ids={hdr}"))
    assert dres["enabled"] is True and len(dres["drafts"]) == 1
    draft = dres["drafts"][0]
    assert set(draft["todo_ids"]) == set(created_ids)
    assert draft["attendees"] == ["zhang.lead", "wang.lead"]
    assert req["no"] in draft["content"] and "http" not in draft["content"]
    assert draft["content"].endswith(f"（请在「{APP_NAME}」处理）")
    assert draft["end_time"] is not None

    # 主审和有效代理可同步该单，未获派的上级、审核岗和开单岗都不能代操作。
    for who in ("lead_a", "lead_b"):
        assert org.ok(org.get(who, f"/api/wecom/todos/drafts?ids={hdr}"))["drafts"] == [draft]
    for who in ("b1", "head", "vp", "keeper"):
        assert org.ok(org.get(who, f"/api/wecom/todos/drafts?ids={hdr}"))["drafts"] == []
        assert org.post(who, "/api/wecom/todos/bind", {"todo_ids": created_ids, "wecom_todo_id": "wx-hack"}).status_code == 403
        assert org.post(who, "/api/wecom/todos/fallback", {"todo_ids": created_ids}).status_code == 403

    # 3. 绑定前端 ww.createTodo 返回的 todoId：同时给处理人排队补发可点击直达的应用消息卡片（重复绑定 / fallback 均不重发）
    bres = org.ok(org.post("a1", "/api/wecom/todos/bind", {"todo_ids": created_ids, "wecom_todo_id": "wx-todo-001"}))
    assert bres == {"ok": True, "bound": 2, "wecom_todo_id": "wx-todo-001", "pushed": 2}
    assert org.ok(org.post("a1", "/api/wecom/todos/fallback", {"todo_ids": created_ids})) == {"ok": True, "queued": 0}

    async def _push_bound() -> None:
        async with dbmod.SessionLocal() as db:
            assert await wecom.push_pending(db, created_ids) == {"sent": 2, "failed": 0}
            await db.commit()
            sent_to = {u[0]: url for u, _, url in wx.sent}
            assert sent_to == {
                "zhang.lead": f"https://rmlm.example.com/m/req/{req['id']}",
                "wang.lead": f"https://rmlm.example.com/m/req/{req['id']}",
            }
            for tid in created_ids:
                assert (await db.get(Todo, tid)).push_state == "SENT"

    asyncio.run(_push_bound())
    # 再次绑定已发过卡片的待办：不重复补发
    bres_dup = org.ok(org.post("a1", "/api/wecom/todos/bind", {"todo_ids": created_ids, "wecom_todo_id": "wx-todo-001"}))
    assert bres_dup["pushed"] == 0
    wx.sent.clear()
    lead_todos = org.ok(org.get("lead_a", "/api/todos"))
    assert any(t["wecom_todo_id"] == "wx-todo-001" and t["wecom_todo_state"] == "OPEN" for t in lead_todos)

    # 4. 企微客户端内审核通过：原审核待办进入 CLOSING，且为领料专员生成待开单待办（透出在响应头，不直接发消息卡片）
    dec_resp = org.c.post(f"/api/requisitions/{req['id']}/decide", headers=wx_headers("lead_a"), json={"approve": True})
    org.ok(dec_resp)
    issue_hdr = dec_resp.headers.get("X-WeCom-Todos", "")
    assert issue_hdr and len(issue_hdr.split(",")) == 1
    issue_id = int(issue_hdr)

    async def _close_native() -> None:
        async with dbmod.SessionLocal() as db:
            appr_todos = list((await db.scalars(select(Todo).where(Todo.id.in_(created_ids)))).all())
            assert all(t.state == "DONE" and t.wecom_todo_state == "CLOSING" for t in appr_todos)
            assert await wecom.close_pending_todos(db) == {"closed": 1, "failed": 0}
            await db.commit()
            assert wx.todo_updates == [("wx-todo-001", 0, None)]
            appr_todos2 = list((await db.scalars(select(Todo).where(Todo.id.in_(created_ids)))).all())
            assert all(t.wecom_todo_state == "CLOSED" for t in appr_todos2)

    asyncio.run(_close_native())

    # 4b. 模拟企微内取消/唤起失败：前端调用 /api/wecom/todos/fallback 兜底发消息卡片给领料专员
    assert org.ok(org.post("lead_a", "/api/wecom/todos/fallback", {"todo_ids": [issue_id]})) == {"ok": True, "queued": 1}
    assert org.ok(org.post("lead_a", "/api/wecom/todos/fallback", {"todo_ids": [issue_id]})) == {"ok": True, "queued": 0}

    async def _push_fallback() -> None:
        async with dbmod.SessionLocal() as db:
            assert await wecom.push_pending(db, [issue_id]) == {"sent": 1, "failed": 0}
            await db.commit()
            assert any(u == ["chen.keeper"] for u, _, _ in wx.sent)

    asyncio.run(_push_fallback())

    # 5. 并发兜底：如果绑定时站内待办已关闭，立即排入 CLOSING、不补发卡片，并在重试失败 3 次后置 CLOSE_FAIL
    wx.todo_fail = True
    late_res = org.ok(org.post("a1", "/api/wecom/todos/bind", {"todo_ids": created_ids, "wecom_todo_id": "wx-todo-late"}))
    assert late_res["pushed"] == 0

    async def _retry_late() -> None:
        async with dbmod.SessionLocal() as db:
            for _ in range(3):
                res = await wecom.retry_pending(db)
                assert res["todo_close_failed"] >= 0
            await db.commit()
            late = list((await db.scalars(select(Todo).where(Todo.id.in_(created_ids)))).all())
            assert all(t.wecom_todo_state == "CLOSE_FAIL" and t.wecom_todo_tries == 3 for t in late)

    asyncio.run(_retry_late())

    # 6. JS-SDK 签名接口校验（去 # 片段 + SHA-1 算法一致）
    sig = org.ok(org.get("a1", "/api/wecom/jssdk/signature", params={"url": "https://rmlm.example.com/m/apply#top"}))
    assert sig["corp_id"] == "ww-test" and sig["agent_id"] == 1000002
    expect_cfg = hashlib.sha1(
        f"jsapi_ticket=corp-ticket-1&noncestr={sig['config']['nonceStr']}&timestamp={sig['config']['timestamp']}&url=https://rmlm.example.com/m/apply".encode()
    ).hexdigest()
    expect_agt = hashlib.sha1(
        f"jsapi_ticket=agent-ticket-1&noncestr={sig['agent']['nonceStr']}&timestamp={sig['agent']['timestamp']}&url=https://rmlm.example.com/m/apply".encode()
    ).hexdigest()
    assert sig["config"]["signature"] == expect_cfg and sig["agent"]["signature"] == expect_agt


def test_wecom_jssdk_ticket_cache_and_todo_http(wx_client):
    """验证 WeComClient 的 jsapi_ticket 缓存与 todo/get、todo/update HTTP 协议。"""
    calls = []

    async def _run() -> None:
        c = wx_client(calls)
        try:
            assert await c.jsapi_ticket("corp") == "corp-tk-app-s"
            assert await c.jsapi_ticket("corp") == "corp-tk-app-s"  # 命中缓存，不重复请求
            assert await c.jsapi_ticket("agent") == "agent-tk-agent_config"
            assert await c.jsapi_ticket("agent") == "agent-tk-agent_config"
            assert calls.count("get_jsapi_ticket") == 1 and calls.count("ticket/get") == 1
            assert (await c.get_todo("T1"))["todo_id"] == "T1"
            assert (await c.update_todo("T1", status=0))["errcode"] == 0
            assert "todo/get" in calls and "todo/update" in calls
        finally:
            await c.close()

    asyncio.run(_run())


def test_batch_delete_users_skips_current_and_referenced(org, ref):
    """批量删除：清理无业务记录账号，自动跳过当前管理员和已有业务记录的账号。"""
    u1 = org.ok(org.post("admin", "/api/users", {"username": "tmp_del_1", "name": "临时误建1", "roles": ["USER"]}))
    u2 = org.ok(org.post("admin", "/api/users", {"username": "tmp_del_2", "name": "临时误建2", "roles": ["USER"]}))
    make_req(org, ref, who="a1")  # a1 有业务记录，不能删除
    admin_id, a1_id = ref.user("admin"), ref.user("a1")
    res = org.ok(org.post("admin", "/api/users/batch-delete", {
        "ids": [admin_id, a1_id, u1["id"], u2["id"]],
    }))
    assert res["deleted"] == 2
    skipped_ids = {x["id"] for x in res["skipped"]}
    assert skipped_ids == {admin_id, a1_id}

    async def _verify_del() -> None:
        async with dbmod.SessionLocal() as db:
            assert await db.get(User, u1["id"]) is None and await db.get(User, u2["id"]) is None
            assert await db.get(User, a1_id) is not None

    asyncio.run(_verify_del())


def test_wecom_node_scoped_sync_and_large_scope_guard(org, ref, wx):
    """大企业场景：未设同步节点时防误拉拦截→仅拉部门树→网页选节点→增量单节点同步→每日任务安全退回。"""
    # 构造 1 个根部门 + 6 个子部门（满足 1 in scope_depts 且 > 5 触发大范围防呆）
    wx.scope = ([], [1], [])
    wx.depts = {1: {"id": 1, "name": "集团总部", "parentid": 0, "order": 100}}
    for i in range(10, 16):
        wx.depts[i] = {"id": i, "name": f"部门{i}", "parentid": 1, "order": 50 - i}
    wx.depts[101] = {"id": 101, "name": "研发一组", "parentid": 10, "order": 10}
    wx.directory = {
        "u_rd1": _person("研发甲", dept=101, emp_no="RD01"),
        "u_rd0": _person("研发主管", dept=10, emp_no="RD00"),
        "u_fin": _person("财务乙", dept=11, emp_no="FN01"),
        "u_hr": _person("人事丙", dept=12, emp_no="HR01"),
    }
    a1_id = ref.user("a1")

    async def _bind_hr() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, a1_id)).wecom_userid = "u_hr"
            await db.commit()

    asyncio.run(_bind_hr())

    # 1. 未选节点直接同步：触发大范围防呆，仅拉部门树不拉任何成员
    r0 = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts"))
    assert r0["needs_scope_selection"] is True and r0["mode"] == "depts_only"
    assert r0["depts"] == 8 and r0["members"] == 0

    async def _verify_depts_only() -> None:
        async with dbmod.SessionLocal() as db:
            assert len(await wecom.load_depts_cache(db)) == 8
            assert len(list((await db.scalars(select(WeComMember))).all())) == 0

    asyncio.run(_verify_depts_only())

    # 2. 每日定时任务在未选节点的大企业场景下：安全退回仅核对已开通账号（不拉全公司目录）
    async def _run_daily() -> dict:
        async with dbmod.SessionLocal() as db:
            r = await wecom.daily_sync(db)
            await db.commit()
            return r

    d_res = asyncio.run(_run_daily())
    assert d_res["mode"] == "bound_only" and d_res["checked"] == 1 and d_res["members"] == 0

    # 3. 网页设置同步范围：只选部门 10（含子部门 101）→ 同步后只缓存研发成员，但保留全部 8 个部门树
    sc = org.ok(org.put("admin", "/api/admin/wecom/sync-scope", {"dept_ids": [10], "include_children": True}))
    assert sc["effective_source"] == "web" and sc["dept_ids"] == [10]
    r1 = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts"))
    assert r1["needs_scope_selection"] is False and r1["members"] == 2

    async def _verify_web_scope() -> None:
        async with dbmod.SessionLocal() as db:
            depts_by_id = {d.id: d for d in await wecom.load_depts_cache(db)}
            assert len(depts_by_id) == 8  # 保留完整部门树
            assert depts_by_id[10].members_synced_at is not None
            assert depts_by_id[11].members_synced_at is None
            in_scope = {m.userid for m in (await db.scalars(select(WeComMember).where(WeComMember.in_scope.is_(True)))).all()}
            assert in_scope == {"u_rd0", "u_rd1"}

    asyncio.run(_verify_web_scope())

    # 4. 临时按单节点增量同步部门 11（财务）：新增财务成员，同时保留已同步的研发成员；不额外串行查无关部门的已开通账号
    r2 = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts", {"dept_ids": [11], "include_children": False}))
    assert r2["mode"] == "partial" and r2["members"] == 1 and r2["checked"] == 0

    async def _verify_partial() -> None:
        async with dbmod.SessionLocal() as db:
            in_scope = {m.userid for m in (await db.scalars(select(WeComMember).where(WeComMember.in_scope.is_(True)))).all()}
            assert in_scope == {"u_rd0", "u_rd1", "u_fin"}
            depts_by_id = {d.id: d for d in await wecom.load_depts_cache(db)}
            assert depts_by_id[11].members_synced_at is not None

    asyncio.run(_verify_partial())

    # 5. 仅同步部门树（不拉成员） & 仅核对已开通账号
    r3 = org.ok(org.post("admin", "/api/admin/wecom/sync-depts"))
    assert r3["depts"] == 8 and r3["scope_empty"] is False
    r4 = org.ok(org.post("admin", "/api/admin/wecom/sync-contacts", {"only_bound_users": True}))
    assert r4["mode"] == "bound_only" and r4["checked"] == 1 and r4["members"] == 0

    # 6. 企微单人开通不传密码时，返回并设置该成员的 adt#+工号
    one = org.ok(org.post("admin", "/api/admin/wecom/provision", {"userids": ["u_fin"], "roles": ["USER"]}))
    assert one["created"] == 1 and one["initial_password"] == "adt#FN01"
    assert org.c.post("/api/auth/login", json={"username": "FN01", "password": "adt#FN01"}).status_code == 200


def test_wecom_native_todo_overflow_downgrades_to_card_push(org, ref, wx):
    """开启原生待办弹窗时，若同一事项参与人超过企微原生待办上限（20 人），仍自动降级为应用消息卡片推送，不透出多轮原生弹窗也不截断漏发。"""
    from app.core.security import hash_password

    _enable_native_todo_popup(org)
    lead_a_id, keeper_id = ref.user("lead_a"), ref.user("keeper")
    pw_hash = hash_password("Passw0rd!")

    async def _setup_overflow() -> None:
        async with dbmod.SessionLocal() as db:
            (await db.get(User, lead_a_id)).wecom_userid = "lead.a"
            (await db.get(User, keeper_id)).wecom_userid = "keeper.0"
            for i in range(1, 25):
                db.add(User(
                    username=f"extra_keeper_{i}",
                    name=f"专员{i}",
                    roles="KEEPER,USER",
                    password_hash=pw_hash,
                    wecom_userid=f"keeper.{i}",
                    active=True,
                ))
            await db.commit()

    asyncio.run(_setup_overflow())

    wx_headers = lambda who: {**org._h(who), "User-Agent": "Mozilla/5.0 wxwork/5.0.9"}  # noqa: E731

    # 1. 提交领料申请：仅 1 位直属上级（≤ 20 人），正常透出 X-WeCom-Todos
    create_resp = org.c.post("/api/requisitions", headers=wx_headers("a1"), json={
        "project_id": ref.project("PDJ001"), "reason_code": "R01", "remark": "超限降级验证",
        "expected_return": "2026-11-30", "items": [{"material_id": ref.material("M-CABLE"), "qty": 5}],
    })
    req = org.ok(create_resp)
    assert len([x for x in create_resp.headers.get("X-WeCom-Todos", "").split(",") if x]) == 1

    # 2. 直属上级在企微客户端点击「同意」：25 名领料专员超过 20 人上限，自动降级为消息卡片推送，响应头不再透出 X-WeCom-Todos
    dec_resp = org.c.post(f"/api/requisitions/{req['id']}/decide", headers=wx_headers("lead_a"), json={"approve": True})
    org.ok(dec_resp)
    assert not dec_resp.headers.get("X-WeCom-Todos")

    async def _push_overflow() -> list[int]:
        async with dbmod.SessionLocal() as db:
            issue_todos = list((await db.scalars(
                select(Todo).where(Todo.ref_type == "req", Todo.ref_id == req["id"], Todo.kind == "ISSUE").order_by(Todo.id)
            )).all())
            assert len(issue_todos) == 25
            assert all(t.push_state == "PENDING" for t in issue_todos)
            ids_list = [t.id for t in issue_todos]
            assert await wecom.push_pending(db, ids_list) == {"sent": 25, "failed": 0}
            await db.commit()
            sent_issue_uids = {u[0] for u, title, _ in wx.sent if "待开单" in title}
            assert len(sent_issue_uids) == 25
            return ids_list

    issue_todo_ids = asyncio.run(_push_overflow())

    # 3. 单据详情拉取草稿：超 20 人的同事项不再拆分成多轮原生弹窗草稿；单个专员为自己补推仍可生成 1 条草稿
    ref_drafts = org.ok(org.get("lead_a", f"/api/wecom/todos/drafts?ref_type=req&ref_id={req['id']}"))
    assert ref_drafts["drafts"] == []
    assert ref_drafts["fallback_todo_ids"] == []  # 已经推送过卡片，不再重复进入 fallback

    single_id = issue_todo_ids[0]
    one_draft = org.ok(org.get("keeper", f"/api/wecom/todos/drafts?ids={single_id}"))
    assert len(one_draft["drafts"]) == 1 and one_draft["drafts"][0]["attendees"] == ["keeper.0"]

    # 4. 若直接传 25 条未推过卡片的待办 ID 给 drafts 接口：drafts 为空，全部 25 条落入 fallback_todo_ids 不截断
    async def _reset_push_state() -> None:
        async with dbmod.SessionLocal() as db:
            for t in (await db.scalars(select(Todo).where(Todo.id.in_(issue_todo_ids)))).all():
                t.push_state = None
            await db.commit()

    asyncio.run(_reset_push_state())
    ids_param = ",".join(str(tid) for tid in issue_todo_ids)
    over_res = org.ok(org.get("lead_a", f"/api/wecom/todos/drafts?ids={ids_param}"))
    assert over_res["drafts"] == []
    assert len(over_res["fallback_todo_ids"]) == 25


def test_batch_update_user_roles_and_self_admin_guard(org, ref):
    """批量修改岗位角色：可一次性收回误授的 KEEPER/FINANCE 角色，且保护当前管理员不被取消 ADMIN。"""
    u1 = org.ok(org.post("admin", "/api/users", {
        "username": "mis_role_1", "name": "误授角色1", "roles": ["USER", "KEEPER", "FINANCE"],
    }))
    u2 = org.ok(org.post("admin", "/api/users", {
        "username": "mis_role_2", "name": "误授角色2", "roles": ["USER", "KEEPER"],
    }))
    admin_id = ref.user("admin")
    res = org.ok(org.post("admin", "/api/users/batch-roles", {
        "ids": [admin_id, u1["id"], u2["id"]],
        "roles": ["USER"],
    }))
    assert res["updated"] == 2
    assert res["roles"] == ["USER"]
    assert [x["id"] for x in res["skipped"]] == [admin_id]

    async def _verify_roles() -> None:
        async with dbmod.SessionLocal() as db:
            assert (await db.get(User, u1["id"])).role_set == {"USER"}
            assert (await db.get(User, u2["id"])).role_set == {"USER"}
            assert "ADMIN" in (await db.get(User, admin_id)).role_set

    asyncio.run(_verify_roles())
    assert org.post("admin", "/api/users/batch-roles", {"ids": [u1["id"]], "roles": ["NO_SUCH_ROLE"]}).status_code == 400

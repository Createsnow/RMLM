"""企业微信 HTTP 接口客户端（纯协议层，仅依赖 config / errors / constants）。"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import logging
import time
from urllib.parse import quote

import httpx

from ...core.config import settings
from ...core.errors import BizError
from .constants import (
    ACTIVE_STATUSES,
    API_FORBIDDEN,
    DEPT_NOT_FOUND,
    IP_NOT_ALLOWED,
    NO_PRIVILEGE,
    STATUS_DISABLED,
    STATUS_QUIT,
    TOKEN_ERRORS,
    USER_NOT_FOUND,
    WeComError,
)

log = logging.getLogger("rmlm.wecom")
_MEMBER_STATUSES = (*ACTIVE_STATUSES, STATUS_DISABLED, STATUS_QUIT)


def is_single_userid(value: str) -> bool:
    """消息卡按个人授权。保留正常账号原值，拒绝全员标识、列表分隔符和空白控制字符。"""
    return (
        isinstance(value, str) and bool(value) and value.isprintable()
        and value.casefold() != "@all"
        and not any(ch.isspace() or ch in "|｜,，;；、" for ch in value)
    )


class DirectoryIncomplete(WeComError):
    """目录读取不完整。调用方需保留原快照，不能把未读到的记录视作已移出。"""

    def __init__(self, resource: str, resource_id: str | int, code: int | None = None) -> None:
        self.resource = resource
        self.resource_id = str(resource_id)
        label = {
            "agent": "应用可见范围", "department": "部门", "members": "部门成员",
            "tag": "标签", "user": "成员",
        }[resource]
        self.reason, message = {
            NO_PRIVILEGE: ("no_privilege", "无权读取"),
            API_FORBIDDEN: ("api_forbidden", "接口未授权"),
            DEPT_NOT_FOUND: ("not_found", "部门不存在"),
            USER_NOT_FOUND: ("not_found", "成员不存在"),
        }.get(code, ("invalid_response", "返回数据不完整"))
        suffix = f"（{code}）" if code is not None else ""
        super().__init__(f"企微{label} {resource_id} {message}{suffix}", code)


@contextmanager
def directory_read(resource: str, resource_id: str | int) -> Iterator[None]:
    """只转换目录读取受限的错误。网络异常等仍由原有任务失败流程处理。"""
    try:
        yield
    except DirectoryIncomplete:
        raise
    except WeComError as exc:
        if exc.code in (NO_PRIVILEGE, API_FORBIDDEN, DEPT_NOT_FOUND, USER_NOT_FOUND):
            raise DirectoryIncomplete(resource, resource_id, exc.code) from exc
        raise


def _valid_scope(users: list, *id_lists: list) -> bool:
    """范围中任一项缺失标识都会缩小拉取范围，不可静默丢弃。"""
    if not isinstance(users, list):
        return False
    for row in users:
        if not isinstance(row, dict) or not isinstance(row.get("userid"), str) or not row["userid"].strip():
            return False
    return all(isinstance(ids, list) and all(str(i).isdigit() for i in ids) for ids in id_lists)


def _valid_departments(rows: list) -> bool:
    return isinstance(rows, list) and all(isinstance(d, dict) and str(d.get("id")).isdigit() for d in rows)


def member_status(info: dict, uid: str) -> int:
    """只采信身份匹配且已明确返回的成员状态，不能将缺失值、布尔值或未知代码视为在职。"""
    actual = info.get("userid") if isinstance(info, dict) else None
    if not isinstance(actual, str) or not actual or actual.casefold() != uid.casefold():
        raise DirectoryIncomplete("user", uid)
    status = info.get("status")
    if isinstance(status, str) and len(status) == 1 and status.isdecimal():
        status = int(status)
    if type(status) is not int or status not in _MEMBER_STATUSES:
        raise DirectoryIncomplete("user", uid)
    return status


async def fetch_directory_user(client: WeComClient, uid: str) -> dict:
    """列表中有该成员，详情读取失败时整份目录不完整。"""
    with directory_read("user", uid):
        info = await client.get_user(uid)
    member_status(info, uid)
    return info


async def fetch_user(client: WeComClient, uid: str) -> tuple[str, dict | None]:
    """单独核对已绑定账号，区分已删除、无权查看和身份或状态无法核实。"""
    try:
        info = await client.get_user(uid)
        member_status(info, uid)
        return "OK", info
    except DirectoryIncomplete:
        return "INVALID", None
    except WeComError as e:
        if e.code == USER_NOT_FOUND:
            return "NOT_FOUND", None
        if e.code in (NO_PRIVILEGE, API_FORBIDDEN):
            return "NO_PRIVILEGE", None
        raise


class WeComClient:
    _tokens: dict[str, tuple[str, float]] = {}  # secret → (token, 过期时间)；进程内缓存，所有实例共用
    _tickets: dict[tuple[str, str, str], tuple[str, float]] = {}  # (corp_id, secret, kind) → (ticket, 过期时间)

    def __init__(
        self,
        corp_id: str | None = None,
        agent_id: str | None = None,
        secret: str | None = None,
        contact_secret: str | None = None,
        base: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.corp_id = corp_id or settings.wecom_corp_id
        self.agent_id = agent_id or settings.wecom_agent_id
        self.secret = secret or settings.wecom_secret
        self.contact_secret = contact_secret or settings.wecom_contact_secret or self.secret
        self.base = (base or settings.wecom_api_base).rstrip("/")
        # trust_env=False：直连企微接口，不走本机系统代理 / HTTP_PROXY（避免代理节点出口 IP 触发 60020）
        self.http = httpx.AsyncClient(timeout=15, trust_env=False, transport=transport)

    async def close(self) -> None:
        await self.http.aclose()

    async def __aenter__(self) -> "WeComClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    # -- 基础 --
    async def token(self, secret: str, refresh: bool = False) -> str:
        hit = self._tokens.get(secret)
        if hit and not refresh and hit[1] > time.time():
            return hit[0]
        data = await self._raw("GET", "/cgi-bin/gettoken", params={"corpid": self.corp_id, "corpsecret": secret})
        tok = data["access_token"]
        self._tokens[secret] = (tok, time.time() + int(data.get("expires_in", 7200)) - 300)
        return tok

    async def _raw(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
        try:
            resp = await self.http.request(method, self.base + path, params=params, json=body)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as e:
            raise WeComError(f"连接企业微信失败：{e}") from e
        except ValueError as e:
            raise WeComError("企业微信返回的不是 JSON") from e
        code = data.get("errcode", 0)
        if code:
            errmsg = data.get("errmsg") or ""
            if code == IP_NOT_ALLOWED:
                raise WeComError(
                    f"企业微信接口错误 {code}：{errmsg}（请在企微管理后台将该出口 IP 加入自建应用「企业可信 IP」，并确认运行环境未开启全局代理/VPN）",
                    code,
                )
            raise WeComError(f"企业微信接口错误 {code}：{errmsg}", code)
        return data

    async def call(self, method: str, path: str, secret: str, params: dict | None = None, body: dict | None = None) -> dict:
        """带 access_token 调用；token 失效时刷新重试一次。"""
        for attempt in (0, 1):
            p = dict(params or {}, access_token=await self.token(secret, refresh=attempt == 1))
            try:
                return await self._raw(method, path, params=p, body=body)
            except WeComError as e:
                if e.code in TOKEN_ERRORS and attempt == 0:
                    continue
                raise
        raise WeComError("企业微信 access_token 刷新失败")

    # -- 网页授权 --
    def authorize_url(self, redirect_uri: str, state: str) -> str:
        return (
            "https://open.weixin.qq.com/connect/oauth2/authorize"
            f"?appid={self.corp_id}&redirect_uri={quote(redirect_uri, safe='')}"
            f"&response_type=code&scope=snsapi_base&state={quote(state, safe='')}"
            f"&agentid={self.agent_id}#wechat_redirect"
        )

    async def user_by_code(self, code: str) -> str:
        data = await self.call("GET", "/cgi-bin/auth/getuserinfo", self.secret, params={"code": code})
        uid = data.get("userid") or data.get("UserId")
        if not uid:
            raise WeComError("不是本企业成员，无法登录")
        return uid

    # -- 通讯录（只读；应用可见范围 / 部门树 / 成员详情优先用应用 Secret，兼容通讯录同步 Secret）--
    async def agent_scope(self) -> tuple[list[str], list[int], list[int]]:
        """获取自建应用的可见范围：(单独授权的 userid 列表, 部门 ID 列表, 标签 ID 列表)。"""
        with directory_read("agent", self.agent_id):
            data = await self.call("GET", "/cgi-bin/agent/get", self.secret, params={"agentid": self.agent_id})
        users = (data.get("allow_userinfos") or {}).get("user", [])
        parties = (data.get("allow_partys") or {}).get("partyid", [])
        tags = (data.get("allow_tags") or {}).get("tagid", [])
        if not _valid_scope(users, parties, tags):
            raise DirectoryIncomplete("agent", self.agent_id)
        return (list(dict.fromkeys(row["userid"] for row in users)),
                list(dict.fromkeys(map(int, parties))), list(dict.fromkeys(map(int, tags))))

    @staticmethod
    def _norm_dept(d: dict) -> dict:
        did = int(d["id"])
        return {
            "id": did,
            "name": (d.get("name") or "").strip() or f"部门 {did}",
            "parentid": int(d.get("parentid") or 0),
            "order": int(d.get("order") or 0),
        }

    async def get_department(self, dept_id: int) -> dict:
        """仅接口未授权时尝试通讯录 Secret。无权查看的部门不能伪装为成功读取。"""
        with directory_read("department", dept_id):
            try:
                data = await self.call("GET", "/cgi-bin/department/get", self.secret, params={"id": dept_id})
            except WeComError as e:
                if e.code != API_FORBIDDEN or self.contact_secret == self.secret:
                    raise
                data = await self.call("GET", "/cgi-bin/department/get", self.contact_secret, params={"id": dept_id})
        d = data.get("department")
        if not isinstance(d, dict) or str(d.get("id")) != str(dept_id):
            raise DirectoryIncomplete("department", dept_id)
        return self._norm_dept(d)

    async def list_departments(self, root: int | None = None) -> list[dict]:
        """获取指定部门（含子部门）详情列表；department/list 受限时自动退回 simplelist + department/get。"""
        params = {"id": root} if root is not None else {}
        try:
            data = await self.call("GET", "/cgi-bin/department/list", self.secret, params=params)
            rows = data.get("department")
            if rows and _valid_departments(rows):
                return [self._norm_dept(d) for d in rows]
        except WeComError as e:
            if e.code != API_FORBIDDEN:
                raise
        sdata = await self.call("GET", "/cgi-bin/department/simplelist", self.contact_secret, params=params)
        rows = sdata.get("department_id")
        if not _valid_departments(rows):
            raise DirectoryIncomplete("department", root or "全部")
        out: list[dict] = []
        for row in rows:
            out.append(await self.get_department(int(row["id"])))
        return out

    async def department_users(self, dept_id: int) -> list[dict]:
        """获取单个部门的成员详情列表（不递归子部门）；user/list 受限时退回 simplelist + user/get。"""
        return await self._department_users(dept_id, fetch_child=0)

    async def department_users_recursive(self, dept_id: int) -> list[dict]:
        """一次拉取指定部门及其全部子部门的成员详情列表（fetch_child=1）；受限时自动回退。"""
        return await self._department_users(dept_id, fetch_child=1)

    async def _department_users(self, dept_id: int, fetch_child: int) -> list[dict]:
        # 只有明确返回的空列表才表示无人。缺少列表或某一条成员详情时不能覆盖原目录。
        try:
            data = await self.call(
                "GET",
                "/cgi-bin/user/list",
                self.secret,
                params={"department_id": dept_id, "fetch_child": fetch_child},
            )
        except WeComError as e:
            if e.code != API_FORBIDDEN:
                raise
        else:
            return self._member_rows(data, dept_id)
        params = {"department_id": dept_id}
        if fetch_child:
            params["fetch_child"] = fetch_child
        data = await self.call("GET", "/cgi-bin/user/simplelist", self.contact_secret, params=params)
        return [await fetch_directory_user(self, row["userid"]) for row in self._member_rows(data, dept_id)]

    @staticmethod
    def _member_rows(data: dict, dept_id: int) -> list[dict]:
        rows = data.get("userlist")
        if not _valid_scope(rows):
            raise DirectoryIncomplete("members", dept_id)
        return rows

    async def department_ids(self, root: int) -> set[int]:
        data = await self.call("GET", "/cgi-bin/department/simplelist", self.contact_secret, params={"id": root})
        return {int(d["id"]) for d in data.get("department_id", [])} | {root}

    async def user_ids(self, departments: set[int]) -> list[str]:
        """获取指定部门集合内的成员 ID 列表并去重。"""
        if not departments:
            return []
        if self.contact_secret != self.secret:
            try:
                return await self._user_ids_by_cursor(departments)
            except WeComError as e:
                if e.code != API_FORBIDDEN:
                    raise
                log.warning("user/list_id 返回 48002（WECOM_CONTACT_SECRET 不是通讯录同步 Secret？），改为逐个部门获取成员")
        return await self._user_ids_by_department(departments)

    async def tag_users(self, tag_id: int) -> tuple[list[str], list[int]]:
        """获取指定企微标签下的成员 UserID 列表和部门 ID 列表。"""
        data = await self.call("GET", "/cgi-bin/tag/get", self.contact_secret, params={"tagid": tag_id})
        users, parties = data.get("userlist", []), data.get("partylist", [])
        if ("userlist" not in data and "partylist" not in data) or not _valid_scope(users, parties):
            raise DirectoryIncomplete("tag", tag_id)
        return list(dict.fromkeys(row["userid"] for row in users)), list(dict.fromkeys(map(int, parties)))

    async def _user_ids_by_department(self, departments: set[int]) -> list[str]:
        out = []
        for d in sorted(departments):
            data = await self.call("GET", "/cgi-bin/user/simplelist", self.contact_secret, params={"department_id": d})
            out.extend(row["userid"] for row in data.get("userlist", []))
        return list(dict.fromkeys(out))

    async def _user_ids_by_cursor(self, departments: set[int] | None) -> list[str]:
        out, cursor = [], ""
        while True:
            body: dict = {"limit": 10000}
            if cursor:
                body["cursor"] = cursor
            data = await self.call("POST", "/cgi-bin/user/list_id", self.contact_secret, body=body)
            for row in data.get("dept_user", []):
                if departments is None or int(row.get("department", 0)) in departments:
                    out.append(row["userid"])
            cursor = data.get("next_cursor") or ""
            if not cursor:
                return list(dict.fromkeys(out))

    async def get_user(self, userid: str) -> dict:
        return await self.call("GET", "/cgi-bin/user/get", self.contact_secret, params={"userid": userid})

    # -- JS-SDK 票据 --
    async def jsapi_ticket(self, kind: str = "corp", refresh: bool = False) -> str:
        """获取 JS-SDK 票据并进程内缓存：kind='corp' 企业级票据 / kind='agent' 应用级 agent_config 票据。"""
        if kind not in ("corp", "agent"):
            raise WeComError(f"未知的 jsapi_ticket 类型：{kind}")
        key = (self.corp_id, self.secret, kind)
        hit = self._tickets.get(key)
        if hit and not refresh and hit[1] > time.time():
            return hit[0]
        if kind == "agent":
            data = await self.call("GET", "/cgi-bin/ticket/get", self.secret, params={"type": "agent_config"})
        else:
            data = await self.call("GET", "/cgi-bin/get_jsapi_ticket", self.secret)
        ticket = data.get("ticket") or ""
        if not ticket:
            raise WeComError("企业微信未返回 jsapi_ticket")
        self._tickets[key] = (ticket, time.time() + int(data.get("expires_in", 7200)) - 300)
        return ticket

    # -- 原生待办（服务端详情查询与状态销项）--
    async def get_todo(self, todo_id: str) -> dict:
        """获取企业微信原生待办详情。"""
        return await self.call("POST", "/cgi-bin/todo/get", self.secret, body={"todo_id": todo_id})

    async def update_todo(
        self,
        todo_id: str,
        *,
        status: int | None = None,
        attendees: list[dict] | None = None,
    ) -> dict:
        """更新企业微信原生待办状态（status: 0 完成 / 1 进行中）。"""
        body: dict = {"todo_id": todo_id}
        if status is not None:
            body["status"] = int(status)
        if attendees:
            body["attendees"] = attendees
        return await self.call("POST", "/cgi-bin/todo/update", self.secret, body=body)

    # -- 消息（纯通知类使用自建应用文本卡片通道）--
    async def send_card(
        self,
        userids: list[str],
        title: str,
        description: str,
        url: str,
        btntxt: str = "查看",
    ) -> dict:
        if not isinstance(userids, list) or len(userids) != 1 or not is_single_userid(userids[0]):
            raise WeComError("消息卡只能发送给一位企微成员，请检查账号绑定")
        btn = (btntxt or "查看").strip()[:12] or "查看"
        body = {
            "touser": userids[0],
            "msgtype": "textcard",
            "agentid": int(self.agent_id),
            "textcard": {"title": title[:60], "description": description[:250], "url": url, "btntxt": btn},
        }
        data = await self.call("POST", "/cgi-bin/message/send", self.secret, body=body)
        if data.get("invaliduser"):
            raise WeComError(f"企微账号无效：{data['invaliduser']}")
        return data


def make_client() -> WeComClient:
    """返回企微客户端；未配置时报错。测试里可替换此函数。"""
    if not settings.wecom_enabled:
        raise BizError("未配置企业微信（WECOM_CORP_ID 等环境变量）")
    return WeComClient()

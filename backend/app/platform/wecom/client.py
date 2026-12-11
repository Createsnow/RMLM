"""企业微信 HTTP 接口客户端（纯协议层，仅依赖 config / errors / constants）。"""
from __future__ import annotations

import logging
import time
from urllib.parse import quote

import httpx

from ...core.config import settings
from ...core.errors import BizError
from .constants import (
    API_FORBIDDEN,
    DEPT_NOT_FOUND,
    IP_NOT_ALLOWED,
    NO_PRIVILEGE,
    TOKEN_ERRORS,
    USER_NOT_FOUND,
    WeComError,
)

log = logging.getLogger("rmlm.wecom")


async def fetch_user(client: WeComClient, uid: str) -> tuple[str, dict | None]:
    """定点查询单个企微成员：区分正常返回、账号已删除（60111）和无权查看（60011）。"""
    try:
        return "OK", await client.get_user(uid)
    except WeComError as e:
        if e.code == USER_NOT_FOUND:
            return "NOT_FOUND", None
        if e.code == NO_PRIVILEGE:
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
        data = await self.call("GET", "/cgi-bin/agent/get", self.secret, params={"agentid": self.agent_id})
        users = [row["userid"] for row in (data.get("allow_userinfos") or {}).get("user", []) if row.get("userid")]
        parties = [int(p) for p in (data.get("allow_partys") or {}).get("partyid", []) if str(p).isdigit()]
        tags = [int(t) for t in (data.get("allow_tags") or {}).get("tagid", []) if str(t).isdigit()]
        return list(dict.fromkeys(users)), list(dict.fromkeys(parties)), list(dict.fromkeys(tags))

    @staticmethod
    def _norm_dept(d: dict) -> dict:
        did = int(d["id"])
        return {
            "id": did,
            "name": (d.get("name") or "").strip() or f"部门 {did}",
            "parentid": int(d.get("parentid") or 0),
            "order": int(d.get("order") or 0),
        }

    async def get_department(self, dept_id: int) -> dict | None:
        """获取单个部门详情；无权读取或不存在时返回 None。"""
        secrets_to_try = [self.secret] if self.contact_secret == self.secret else [self.secret, self.contact_secret]
        for idx, sec in enumerate(secrets_to_try):
            try:
                data = await self.call("GET", "/cgi-bin/department/get", sec, params={"id": dept_id})
            except WeComError as e:
                if e.code == DEPT_NOT_FOUND:
                    return None
                if e.code in (NO_PRIVILEGE, API_FORBIDDEN):
                    if idx + 1 < len(secrets_to_try):
                        continue
                    return None
                raise
            d = data.get("department")
            return self._norm_dept(d) if isinstance(d, dict) and d.get("id") is not None else None
        return None

    async def list_departments(self, root: int | None = None) -> list[dict]:
        """获取指定部门（含子部门）详情列表；department/list 受限时自动退回 simplelist + department/get。"""
        params = {"id": root} if root is not None else {}
        try:
            data = await self.call("GET", "/cgi-bin/department/list", self.secret, params=params)
            rows = [self._norm_dept(d) for d in data.get("department", []) if d.get("id") is not None]
            if rows:
                return rows
        except WeComError as e:
            if e.code not in (API_FORBIDDEN, NO_PRIVILEGE):
                raise
        try:
            sdata = await self.call("GET", "/cgi-bin/department/simplelist", self.contact_secret, params=params)
        except WeComError as e:
            if e.code in (API_FORBIDDEN, NO_PRIVILEGE):
                return []
            raise
        out: list[dict] = []
        for row in sdata.get("department_id", []):
            if row.get("id") is None:
                continue
            did = int(row["id"])
            detail = await self.get_department(did)
            if detail:
                out.append(detail)
            else:
                out.append({
                    "id": did,
                    "name": f"部门 {did}",
                    "parentid": int(row.get("parentid") or 0),
                    "order": int(row.get("order") or 0),
                })
        return out

    async def department_users(self, dept_id: int) -> list[dict]:
        """获取单个部门的成员详情列表（不递归子部门）；user/list 受限时退回 simplelist + user/get。"""
        return await self._department_users(dept_id, fetch_child=0)

    async def department_users_recursive(self, dept_id: int) -> list[dict]:
        """一次拉取指定部门及其全部子部门的成员详情列表（fetch_child=1）；受限时自动回退。"""
        return await self._department_users(dept_id, fetch_child=1)

    async def _department_users(self, dept_id: int, fetch_child: int) -> list[dict]:
        try:
            data = await self.call(
                "GET",
                "/cgi-bin/user/list",
                self.secret,
                params={"department_id": dept_id, "fetch_child": fetch_child},
            )
            return [row for row in data.get("userlist", []) if row.get("userid")]
        except WeComError as e:
            if e.code == NO_PRIVILEGE:
                return []
            if e.code != API_FORBIDDEN:
                raise
        try:
            s_params: dict = {"department_id": dept_id}
            if fetch_child:
                s_params["fetch_child"] = fetch_child
            sdata = await self.call("GET", "/cgi-bin/user/simplelist", self.contact_secret, params=s_params)
        except WeComError as e:
            if e.code == NO_PRIVILEGE:
                return []
            raise
        out: list[dict] = []
        for row in sdata.get("userlist", []):
            uid = row.get("userid")
            if not uid:
                continue
            flag, info = await fetch_user(self, uid)
            if flag == "OK" and info is not None:
                out.append(info)
        return out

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
        uids = [row["userid"] for row in data.get("userlist", []) if row.get("userid")]
        pids = [int(p) for p in data.get("partylist", []) if str(p).isdigit()]
        return list(dict.fromkeys(uids)), list(dict.fromkeys(pids))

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
        btn = (btntxt or "查看").strip()[:12] or "查看"
        body = {
            "touser": "|".join(userids),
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

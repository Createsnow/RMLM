"""企业微信对接：身份登录、通讯录目录同步与点选开通、消息推送。

按业务方案，企微承担四件事：
1. 身份登录：手机端用网页授权（snsapi_base）免密登录，经手人身份以企微 UserID 为准；
2. 入口：应用主页设为 {RMLM_PUBLIC_URL}/，挂在企微工作台；点开就是 RMLM 网页（手机 / 电脑企微都可用），前端按屏幕宽度自动选界面；
3. 通讯录：同步可见范围的部门树与成员目录到缓存表（wecom_dept / wecom_member），由管理员在「从企微开通」中按部门或搜索点选开通系统账号，绝不自动扩员；同步时同时核对已开通账号的姓名、工号、职务、直属上级与离职状态（离职且名下有结存的先派待办）；
4. 消息推送：每条站内待办同时推送一条企微应用消息（文本卡片），点开直达对应页面。

推送不影响业务：站内待办是准；推送失败最多重试 3 次，之后放弃并标记 FAIL。
没有配置企微（WECOM_CORP_ID 等）时，以上功能全部关闭，系统按账号密码登录 + 站内待办运行。
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from urllib.parse import quote

import httpx
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from .. import clock
from ..config import settings
from ..errors import BizError
from ..models import JobRun, LedgerLine, Todo, User, WeComDept, WeComMember
from ..perms import ROLES
from ..security import hash_password
from . import ledger
from .common import add_todo, close_todos, users_with_role

log = logging.getLogger("rmlm.wecom")

JOB = "wecom_contacts"
MAX_TRIES = 3
TOKEN_ERRORS = {40014, 42001}  # access_token 无效 / 过期
API_FORBIDDEN = 48002  # 该 Secret 无权调用此接口
DEPT_NOT_FOUND = 60003  # 部门不存在
NO_PRIVILEGE = 60011  # 无权读取该成员或部门（通常因不在应用可见范围内）
IP_NOT_ALLOWED = 60020  # 调用出口 IP 不在企微自建应用的企业可信 IP 白名单内
USER_NOT_FOUND = 60111  # 成员在企业微信中不存在（已删除）
STATUS_ACTIVE, STATUS_DISABLED, STATUS_UNACTIVATED, STATUS_QUIT = 1, 2, 4, 5
ACTIVE_STATUSES = (STATUS_ACTIVE, STATUS_UNACTIVATED)
DEFAULT_EMP_NO_ATTRS = (
    "工号", "员工工号", "员工编号", "人员编号", "编号",
    "emp_no", "employee_no", "employeeid", "job_number",
)


class WeComError(RuntimeError):
    def __init__(self, msg: str, code: int | None = None) -> None:
        super().__init__(msg)
        self.code = code


# ------------------------------------------------------------------ 接口客户端
class WeComClient:
    _tokens: dict[str, tuple[str, float]] = {}  # secret → (token, 过期时间)；进程内缓存，所有实例共用
    _lock = threading.Lock()

    def __init__(self, corp_id: str | None = None, agent_id: str | None = None, secret: str | None = None,
                 contact_secret: str | None = None, base: str | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.corp_id = corp_id or settings.wecom_corp_id
        self.agent_id = agent_id or settings.wecom_agent_id
        self.secret = secret or settings.wecom_secret
        self.contact_secret = contact_secret or settings.wecom_contact_secret or self.secret
        self.base = (base or settings.wecom_api_base).rstrip("/")
        # trust_env=False：直连企微接口，不走本机系统代理 / HTTP_PROXY（避免代理节点出口 IP 触发 60020）
        self.http = httpx.Client(timeout=15, trust_env=False, transport=transport)

    def close(self) -> None:
        self.http.close()

    # -- 基础 --
    def token(self, secret: str, refresh: bool = False) -> str:
        with self._lock:
            hit = self._tokens.get(secret)
            if hit and not refresh and hit[1] > time.time():
                return hit[0]
        data = self._raw("GET", "/cgi-bin/gettoken", params={"corpid": self.corp_id, "corpsecret": secret})
        tok = data["access_token"]
        with self._lock:
            self._tokens[secret] = (tok, time.time() + int(data.get("expires_in", 7200)) - 300)
        return tok

    def _raw(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
        try:
            resp = self.http.request(method, self.base + path, params=params, json=body)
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

    def call(self, method: str, path: str, secret: str, params: dict | None = None, body: dict | None = None) -> dict:
        """带 access_token 调用；token 失效时刷新重试一次。"""
        for attempt in (0, 1):
            p = dict(params or {}, access_token=self.token(secret, refresh=attempt == 1))
            try:
                return self._raw(method, path, params=p, body=body)
            except WeComError as e:
                if e.code in TOKEN_ERRORS and attempt == 0:
                    continue
                raise
        raise WeComError("企业微信 access_token 刷新失败")

    # -- 网页授权 --
    def authorize_url(self, redirect_uri: str, state: str) -> str:
        return ("https://open.weixin.qq.com/connect/oauth2/authorize"
                f"?appid={self.corp_id}&redirect_uri={quote(redirect_uri, safe='')}"
                f"&response_type=code&scope=snsapi_base&state={quote(state, safe='')}"
                f"&agentid={self.agent_id}#wechat_redirect")

    def user_by_code(self, code: str) -> str:
        data = self.call("GET", "/cgi-bin/auth/getuserinfo", self.secret, params={"code": code})
        uid = data.get("userid") or data.get("UserId")
        if not uid:
            raise WeComError("不是本企业成员，无法登录")
        return uid

    # -- 通讯录（只读；应用可见范围 / 部门树 / 成员详情优先用应用 Secret，兼容通讯录同步 Secret）--
    def agent_scope(self) -> tuple[list[str], list[int], list[int]]:
        """获取自建应用的可见范围：(单独授权的 userid 列表, 部门 ID 列表, 标签 ID 列表)。"""
        data = self.call("GET", "/cgi-bin/agent/get", self.secret, params={"agentid": self.agent_id})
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

    def get_department(self, dept_id: int) -> dict | None:
        """获取单个部门详情；无权读取或不存在时返回 None。"""
        secrets_to_try = [self.secret] if self.contact_secret == self.secret else [self.secret, self.contact_secret]
        for idx, sec in enumerate(secrets_to_try):
            try:
                data = self.call("GET", "/cgi-bin/department/get", sec, params={"id": dept_id})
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

    def list_departments(self, root: int | None = None) -> list[dict]:
        """获取指定部门（含子部门）详情列表；department/list 受限时自动退回 simplelist + department/get。"""
        params = {"id": root} if root is not None else {}
        try:
            data = self.call("GET", "/cgi-bin/department/list", self.secret, params=params)
            rows = [self._norm_dept(d) for d in data.get("department", []) if d.get("id") is not None]
            if rows:
                return rows
        except WeComError as e:
            if e.code not in (API_FORBIDDEN, NO_PRIVILEGE):
                raise
        try:
            sdata = self.call("GET", "/cgi-bin/department/simplelist", self.contact_secret, params=params)
        except WeComError as e:
            if e.code in (API_FORBIDDEN, NO_PRIVILEGE):
                return []
            raise
        out: list[dict] = []
        for row in sdata.get("department_id", []):
            if row.get("id") is None:
                continue
            did = int(row["id"])
            detail = self.get_department(did)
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

    def department_users(self, dept_id: int) -> list[dict]:
        """获取单个部门的成员详情列表（不递归子部门）；user/list 受限时退回 simplelist + user/get。"""
        try:
            data = self.call("GET", "/cgi-bin/user/list", self.secret,
                             params={"department_id": dept_id, "fetch_child": 0})
            return [row for row in data.get("userlist", []) if row.get("userid")]
        except WeComError as e:
            if e.code == NO_PRIVILEGE:
                return []
            if e.code != API_FORBIDDEN:
                raise
        try:
            sdata = self.call("GET", "/cgi-bin/user/simplelist", self.contact_secret,
                              params={"department_id": dept_id})
        except WeComError as e:
            if e.code == NO_PRIVILEGE:
                return []
            raise
        out: list[dict] = []
        for row in sdata.get("userlist", []):
            uid = row.get("userid")
            if not uid:
                continue
            flag, info = _fetch_user(self, uid)
            if flag == "OK" and info is not None:
                out.append(info)
        return out

    def department_ids(self, root: int) -> set[int]:
        data = self.call("GET", "/cgi-bin/department/simplelist", self.contact_secret, params={"id": root})
        return {int(d["id"]) for d in data.get("department_id", [])} | {root}

    def user_ids(self, departments: set[int]) -> list[str]:
        """获取指定部门集合内的成员 ID 列表并去重。

        「获取成员ID列表」（user/list_id）只认通讯录同步 Secret，应用 Secret 调用返回 48002。
        所以没配通讯录同步 Secret 时，直接逐个部门「获取部门成员」（user/simplelist，只含应用可见范围内的人）；
        配了但 list_id 仍返回 48002（比如填的其实是某个应用的 Secret）时，也退回逐个部门获取。
        """
        if not departments:
            return []
        if self.contact_secret != self.secret:
            try:
                return self._user_ids_by_cursor(departments)
            except WeComError as e:
                if e.code != API_FORBIDDEN:
                    raise
                log.warning("user/list_id 返回 48002（WECOM_CONTACT_SECRET 不是通讯录同步 Secret？），改为逐个部门获取成员")
        return self._user_ids_by_department(departments)

    def tag_users(self, tag_id: int) -> tuple[list[str], list[int]]:
        """获取指定企微标签下的成员 UserID 列表和部门 ID 列表。"""
        data = self.call("GET", "/cgi-bin/tag/get", self.contact_secret, params={"tagid": tag_id})
        uids = [row["userid"] for row in data.get("userlist", []) if row.get("userid")]
        pids = [int(p) for p in data.get("partylist", []) if str(p).isdigit()]
        return list(dict.fromkeys(uids)), list(dict.fromkeys(pids))

    def _user_ids_by_department(self, departments: set[int]) -> list[str]:
        out = []
        for d in sorted(departments):
            data = self.call("GET", "/cgi-bin/user/simplelist", self.contact_secret, params={"department_id": d})
            out.extend(row["userid"] for row in data.get("userlist", []))
        return list(dict.fromkeys(out))

    def _user_ids_by_cursor(self, departments: set[int] | None) -> list[str]:
        out, cursor = [], ""
        while True:
            body = {"limit": 10000}
            if cursor:
                body["cursor"] = cursor
            data = self.call("POST", "/cgi-bin/user/list_id", self.contact_secret, body=body)
            for row in data.get("dept_user", []):
                if departments is None or int(row.get("department", 0)) in departments:
                    out.append(row["userid"])
            cursor = data.get("next_cursor") or ""
            if not cursor:
                return list(dict.fromkeys(out))

    def get_user(self, userid: str) -> dict:
        return self.call("GET", "/cgi-bin/user/get", self.contact_secret, params={"userid": userid})

    # -- 消息 --
    def send_card(self, userids: list[str], title: str, description: str, url: str) -> dict:
        body = {"touser": "|".join(userids), "msgtype": "textcard", "agentid": int(self.agent_id),
                "textcard": {"title": title[:60], "description": description[:250], "url": url, "btntxt": "查看"}}
        data = self.call("POST", "/cgi-bin/message/send", self.secret, body=body)
        if data.get("invaliduser"):
            raise WeComError(f"企微账号无效：{data['invaliduser']}")
        return data


def make_client() -> WeComClient:
    """返回企微客户端；未配置时报错。测试里可替换此函数。"""
    if not settings.wecom_enabled:
        raise BizError("未配置企业微信（WECOM_CORP_ID 等环境变量）")
    return WeComClient()


# ------------------------------------------------------------------ 登录
def public_base(request_base: str = "") -> str:
    return settings.public_url or request_base.rstrip("/")


def login_url(next_path: str, request_base: str = "") -> dict:
    """生成企微网页授权地址。回调到前端 /login，由前端拿 code 换登录凭证。"""
    if not next_path.startswith("/") or next_path.startswith("//"):
        next_path = "/"
    state = secrets.token_urlsafe(12)
    redirect = f"{public_base(request_base)}/login?next={quote(next_path, safe='/')}"
    client = make_client()
    try:
        return {"url": client.authorize_url(redirect, state), "state": state}
    finally:
        client.close()


def login_by_code(db: Session, code: str) -> User:
    client = make_client()
    try:
        userid = client.user_by_code(code)
    except WeComError as e:
        raise BizError(f"企业微信登录失败：{e}", 401)
    finally:
        client.close()
    u = db.scalar(select(User).where(User.wecom_userid == userid))
    if not u or not u.active:
        raise BizError(f"企业微信账号 {userid} 尚未开通研发物料管家，请联系管理员", 401)
    return u


# ------------------------------------------------------------------ 消息推送
KIND_NAMES = {"APPROVE": "待审核", "SIGN": "待签收", "TRANSFER_CONFIRM": "待确认转交", "OVERDUE": "超期提醒",
              "NOTICE": "通知"}


def link_of(t: Todo) -> str:
    base = settings.public_url
    if t.kind == "APPROVE":
        path = "/m/approve"
    elif t.ref_type == "req" and t.ref_id:
        path = f"/m/req/{t.ref_id}"
    elif t.ref_type == "line" and t.ref_id:
        path = f"/m/line/{t.ref_id}"
    else:
        path = "/m/todos"
    return base + path


def card_of(t: Todo) -> tuple[str, str]:
    kind = "通知" if t.is_notice else KIND_NAMES.get(t.kind, "待办")
    lines = [f"{kind} · {t.created_at:%m-%d %H:%M}"]
    if t.due_at:
        lines.append(f"请在 {t.due_at:%m-%d %H:%M} 前处理")
    if t.level >= 2:
        lines.append("已升级")
    return t.title, "\n".join(lines)


def mark_pending(db: Session, t: Todo) -> None:
    """add_todo 调用：有企微账号的人，待办同时排入推送队列，事务提交后发送。"""
    if not settings.wecom_enabled:
        return
    u = db.get(User, t.user_id)
    if u is None or not u.wecom_userid or not u.active:
        return
    t.push_state = "PENDING"
    db.info.setdefault("wecom_push", []).append(t.id)


def push_pending(db: Session, ids: list[int] | None = None, client: WeComClient | None = None) -> dict:
    """发送待推送的待办。ids 为空时处理全部 PENDING（定时补发）。"""
    stmt = select(Todo).where(Todo.push_state == "PENDING").order_by(Todo.id).limit(500)
    if ids:
        stmt = stmt.where(Todo.id.in_(ids))
    todos = list(db.scalars(stmt))
    stats = {"sent": 0, "failed": 0}
    if not todos:
        return stats
    own = client is None
    client = client or make_client()
    try:
        for t in todos:
            u = db.get(User, t.user_id)
            if not u or not u.wecom_userid:
                t.push_state = None
                continue
            title, desc = card_of(t)
            try:
                client.send_card([u.wecom_userid], title, desc, link_of(t))
                t.push_state = "SENT"
                stats["sent"] += 1
            except WeComError as e:
                t.push_tries += 1
                if t.push_tries >= MAX_TRIES:
                    t.push_state = "FAIL"
                stats["failed"] += 1
                log.warning("push todo %s failed: %s", t.id, e)
    finally:
        if own:
            client.close()
    db.flush()
    return stats


def _push_after_commit(session: Session) -> None:
    ids = session.info.pop("wecom_push", None)
    if not ids or not settings.wecom_enabled:
        return

    def run() -> None:
        from ..db import SessionLocal

        with SessionLocal() as db:
            try:
                push_pending(db, ids)
                db.commit()
            except Exception:  # noqa: BLE001  推送失败留给定时任务补发
                db.rollback()
                log.exception("wecom push failed")

    threading.Thread(target=run, daemon=True, name="wecom-push").start()


def _drop_on_rollback(session: Session) -> None:
    session.info.pop("wecom_push", None)


_installed = False


def install_push_hook() -> None:
    """应用启动时调用：事务提交后再推送，避免推送了一条最终回滚的待办。"""
    global _installed
    if _installed:
        return
    from ..db import SessionLocal

    event.listen(SessionLocal, "after_commit", _push_after_commit)
    event.listen(SessionLocal, "after_soft_rollback", lambda s, _t: _drop_on_rollback(s))
    _installed = True


def retry_pending(db: Session) -> dict | None:
    """每 15 分钟补发：提交后线程没发出去的、发送失败待重试的。"""
    if not settings.wecom_enabled:
        return None
    try:
        return push_pending(db)
    except Exception as e:  # noqa: BLE001
        log.exception("wecom retry failed")
        return {"error": str(e)[:200]}


# ------------------------------------------------------------------ 通讯录同步
def open_lines(db: Session, user_id: int) -> list[LedgerLine]:
    """名下未清零的行（含未签收）。离职 / 调岗前必须清零。"""
    lines = list(db.scalars(select(LedgerLine).where(LedgerLine.holder_id == user_id, LedgerLine.voided.is_(False))))
    calcs = ledger.load(db, lines)
    return [l for l in lines if calcs[l.id].balance > 0 or not l.signed]


def offboard_blockers(db: Session, user_id: int) -> dict[str, list]:
    """离职 / 调岗前必须清理的事项（业务确认 2026-11-25）：
    lines 名下未清零的行；transfers 别人转给他、还没确认的转交（须由发起人撤回或他本人拒绝）；
    reqs 他本人还没开完单的申请（待审核，或审核通过未开够数量；须撤回，否则停用后金蝶单过来仍会给他生成领用行）。"""
    from ..models import Event, Requisition
    from .requisition import issue_done

    transfers = list(db.scalars(select(Event).where(Event.etype == "TRANSFER_REQ", Event.status == "PENDING",
                                                    Event.to_user_id == user_id)))
    reqs = [r for r in db.scalars(select(Requisition).where(Requisition.user_id == user_id,
                                                            Requisition.status.in_(("PENDING", "APPROVED"))))
            if r.status == "PENDING" or not issue_done(db, r)]
    return {"lines": open_lines(db, user_id), "transfers": transfers, "reqs": reqs}


def blockers_text(b: dict) -> str:
    parts = []
    if b["lines"]:
        parts.append(f"名下还有 {len(b['lines'])} 行未清零（须退库或转交）")
    if b["transfers"]:
        parts.append(f"有 {len(b['transfers'])} 笔转给他的转交待确认（须拒绝或由发起人撤回）")
    if b["reqs"]:
        parts.append(f"有 {len(b['reqs'])} 张申请未开完单（{'、'.join(r.no for r in b['reqs'])}，须撤回）")
    return "；".join(parts)


def _descendants(db: Session, uid: int) -> set[int]:
    from ..perms import descendants

    return descendants(db, uid)


def _fetch_user(client: WeComClient, uid: str) -> tuple[str, dict | None]:
    """定点查询单个企微成员：区分正常返回、账号已删除（60111）和无权查看（60011）。"""
    try:
        return "OK", client.get_user(uid)
    except WeComError as e:
        if e.code == USER_NOT_FOUND:
            return "NOT_FOUND", None
        if e.code == NO_PRIVILEGE:
            return "NO_PRIVILEGE", None
        raise


def extract_emp_no(info: dict) -> str | None:
    """从企微成员详情中提取工号：优先匹配 extattr.attrs（其次 external_profile.external_attr）里的自定义字段。"""
    raw_attrs: list = []
    ext = info.get("extattr")
    if isinstance(ext, dict) and isinstance(ext.get("attrs"), list):
        raw_attrs.extend(ext["attrs"])
    eprof = info.get("external_profile")
    if isinstance(eprof, dict) and isinstance(eprof.get("external_attr"), list):
        raw_attrs.extend(eprof["external_attr"])
    if not raw_attrs:
        return None

    custom = [x.strip().lower() for x in settings.wecom_emp_no_attr.split(",") if x.strip()]
    wanted = custom + [x.lower() for x in DEFAULT_EMP_NO_ATTRS]

    def _val(attr: dict) -> str:
        if attr.get("type") not in (None, 0):
            return ""
        text_obj = attr.get("text")
        v = text_obj.get("value") if isinstance(text_obj, dict) else None
        if not v:
            v = attr.get("value")
        return str(v).strip() if v is not None else ""

    by_name: dict[str, str] = {}
    for attr in raw_attrs:
        if not isinstance(attr, dict):
            continue
        k = str(attr.get("name") or "").strip().lower()
        v = _val(attr)
        if k and v and k not in by_name:
            by_name[k] = v
    for w in wanted:
        if w in by_name:
            return by_name[w][:32]
    for k, v in by_name.items():
        if "工号" in k:
            return v[:32]
    return None


def _collect_directory(client: WeComClient) -> tuple[dict[int, dict], dict[str, dict], bool]:
    """拉取企微可见范围内的部门树与成员详情。

    - 若 .env 显式配置了 WECOM_SYNC_DEPTS / WECOM_SYNC_TAGS，则按该白名单范围拉取；
    - 否则自动调用 agent/get 读取自建应用后台配置的「可见范围」（部门 / 标签 / 成员）。
    返回 (dept_map, member_map, scope_empty)。
    """
    if settings.wecom_sync_depts or settings.wecom_sync_tags:
        scope_users: list[str] = []
        scope_depts: list[int] = list(settings.wecom_sync_depts)
        scope_tags: list[int] = list(settings.wecom_sync_tags)
    else:
        scope_users, scope_depts, scope_tags = client.agent_scope()

    for tid in scope_tags:
        try:
            t_users, t_parties = client.tag_users(tid)
        except WeComError as e:
            if e.code == NO_PRIVILEGE:
                log.warning("wecom tag/get %s skipped (60011)", tid)
                continue
            raise
        scope_users.extend(t_users)
        scope_depts.extend(t_parties)

    scope_users = list(dict.fromkeys(scope_users))
    scope_depts = list(dict.fromkeys(scope_depts))
    if not scope_depts and not scope_users:
        return {}, {}, True

    dept_map: dict[int, dict] = {}
    for did in scope_depts:
        try:
            rows = client.list_departments(did)
        except WeComError as e:
            if e.code == NO_PRIVILEGE:
                log.warning("wecom list_departments %s skipped (60011)", did)
                continue
            raise
        for d in rows:
            cur = dept_map.get(d["id"])
            if cur is None or (cur["name"].startswith("部门 ") and not d["name"].startswith("部门 ")):
                dept_map[d["id"]] = d
        if did not in dept_map:
            single = client.get_department(did)
            if single:
                dept_map[did] = single

    member_map: dict[str, dict] = {}
    for did in sorted(set(dept_map) | set(scope_depts)):
        rows = client.department_users(did)
        if rows and did not in dept_map:
            dept_map[did] = {"id": did, "name": f"部门 {did}", "parentid": 0, "order": 0}
        for raw in rows:
            uid = (raw.get("userid") or "").strip()
            if not uid:
                continue
            if uid not in member_map:
                info = dict(raw)
                if not info.get("department"):
                    info["department"] = [did]
                member_map[uid] = info
            else:
                depts = [int(x) for x in (member_map[uid].get("department") or []) if str(x).isdigit()]
                if did not in depts:
                    depts.append(did)
                    member_map[uid]["department"] = depts

    for uid in scope_users:
        if uid in member_map:
            continue
        flag, info = _fetch_user(client, uid)
        if flag != "OK" or info is None:
            continue
        member_map[uid] = info
        for d in info.get("department") or []:
            if str(d).isdigit() and int(d) not in dept_map:
                detail = client.get_department(int(d))
                if detail:
                    dept_map[detail["id"]] = detail

    return dept_map, member_map, False


def _save_directory_cache(db: Session, dept_map: dict[int, dict], member_map: dict[str, dict],
                          replace_scope: bool) -> None:
    """将企微可见范围的部门树与成员目录写入缓存表（绝不自动新建系统账号）。"""
    now = clock.now()
    existing_depts = {d.id: d for d in db.scalars(select(WeComDept))}
    for did, d in dept_map.items():
        row = existing_depts.get(did)
        if row is None:
            db.add(WeComDept(id=did, name=d["name"][:128], parent_id=d["parentid"],
                             sort_order=d["order"], synced_at=now))
        else:
            row.name = d["name"][:128]
            row.parent_id = d["parentid"]
            row.sort_order = d["order"]
            row.synced_at = now
    if replace_scope:
        for did, row in existing_depts.items():
            if did not in dept_map:
                db.delete(row)

    existing_members = {m.userid: m for m in db.scalars(select(WeComMember))}
    for uid, info in member_map.items():
        name = (info.get("name") or "").strip() or uid
        emp_no = extract_emp_no(info)
        pos = (info.get("position") or "").strip()[:64] or None
        email = (info.get("biz_mail") or info.get("email") or "").strip()[:128] or None
        dept_ids = list(dict.fromkeys(int(x) for x in (info.get("department") or []) if str(x).isdigit()))
        raw_main = info.get("main_department")
        main_dept = int(raw_main) if str(raw_main or "").isdigit() and int(raw_main) > 0 else (
            dept_ids[0] if dept_ids else None)
        leaders = [x for x in (info.get("direct_leader") or []) if x and x != uid]
        leader = leaders[0][:64] if leaders else None
        st = int(info.get("status") or STATUS_ACTIVE)
        row = existing_members.get(uid)
        if row is None:
            db.add(WeComMember(userid=uid[:64], name=name[:64], emp_no=emp_no, position=pos, email=email,
                               main_dept_id=main_dept, dept_ids=dept_ids, direct_leader=leader,
                               status=st, in_scope=True, synced_at=now))
        else:
            row.name = name[:64]
            if emp_no is not None:
                row.emp_no = emp_no
            row.position = pos
            if email is not None:
                row.email = email
            row.main_dept_id = main_dept
            row.dept_ids = dept_ids
            row.direct_leader = leader
            row.status = st
            row.in_scope = True
            row.synced_at = now
    if replace_scope:
        for uid, row in existing_members.items():
            if uid not in member_map:
                row.in_scope = False
    db.flush()


def _bind_unbound_from_infos(users: list[User], dir_infos: dict[str, dict], used_wx: set[str]) -> int:
    """按唯一姓名自动绑定系统里已开通但尚未填企微 UserID 的账号；绝不自动新建账号。"""
    if not dir_infos:
        return 0
    name_count: dict[str, int] = {}
    for u in users:
        if u.active and not u.wecom_userid:
            name_count[u.name] = name_count.get(u.name, 0) + 1
    by_name = {u.name: u for u in users if u.active and not u.wecom_userid and name_count[u.name] == 1}
    if not by_name:
        return 0

    candidates: list[tuple[str, dict, str]] = []
    wx_name_count: dict[str, int] = {}
    for uid, info in dir_infos.items():
        if uid in used_wx:
            continue
        if int(info.get("status") or STATUS_ACTIVE) not in ACTIVE_STATUSES:
            continue
        name = (info.get("name") or "").strip()
        if name:
            wx_name_count[name] = wx_name_count.get(name, 0) + 1
            candidates.append((uid, info, name))

    bound = 0
    for uid, info, name in candidates:
        if wx_name_count.get(name) != 1 or name not in by_name:
            continue
        u = by_name.pop(name)
        u.wecom_userid = uid
        used_wx.add(uid)
        bound += 1
    return bound


def _is_gone(uid: str, info: dict | None, deleted_uids: set[str]) -> bool:
    if uid in deleted_uids:
        return True
    return info is not None and int(info.get("status") or STATUS_ACTIVE) in (STATUS_DISABLED, STATUS_QUIT)


def sync_contacts(db: Session, client: WeComClient | None = None) -> dict:
    """同步企微通讯录目录缓存 + 核对已开通账号（绝不自动新建系统账号）。

    1. 自动按企微自建应用的「可见范围」（或 .env 显式配置的 WECOM_SYNC_DEPTS / WECOM_SYNC_TAGS）
       拉取部门架构与成员目录（含姓名、工号、岗位、直属上级）写入缓存表，供管理员按部门/搜索点选开通；
    2. 系统里已开通但未填企微 UserID 的账号，按唯一姓名自动绑定；
    3. 所有已开通且已绑定企微 UserID 的账号，核对更新姓名、岗位、工号、直属上级与离职状态；
    4. 仅当企微明确返回禁用/离职（status 2/5）或账号已删除（60111）时触发离职清零检查；
       返回无权读取（60011）时只跳过并提醒管理员，不误判为离职停用。
    """
    own = client is None
    client = client or make_client()
    stats: dict = {"depts": 0, "members": 0, "scope_empty": False,
                   "checked": 0, "bound": 0, "updated": 0, "manager_set": 0, "deactivated": 0,
                   "blocked": 0, "skipped": 0, "out_of_scope": []}
    users = list(db.scalars(select(User)))
    used_wx = {u.wecom_userid for u in users if u.wecom_userid}
    infos: dict[str, dict] = {}
    deleted_uids: set[str] = set()
    no_priv: list[User] = []

    try:
        dept_map, dir_infos, scope_empty = _collect_directory(client)
        stats["depts"] = len(dept_map)
        stats["members"] = len(dir_infos)
        stats["scope_empty"] = scope_empty
        if not scope_empty:
            _save_directory_cache(db, dept_map, dir_infos, replace_scope=True)
        infos.update(dir_infos)

        stats["bound"] = _bind_unbound_from_infos(users, dir_infos, used_wx)
        targets = [u for u in users if u.active and u.wecom_userid]
        stats["checked"] = len(targets)

        for u in targets:
            uid = u.wecom_userid
            if uid in infos:
                flag, info = "OK", infos[uid]
            else:
                flag, info = _fetch_user(client, uid)
            if flag == "NO_PRIVILEGE":
                stats["skipped"] += 1
                no_priv.append(u)
                continue
            if flag == "NOT_FOUND":
                deleted_uids.add(uid)
                cached = db.get(WeComMember, uid)
                if cached:
                    cached.status, cached.in_scope = STATUS_QUIT, False
                continue
            assert info is not None
            infos[uid] = info
            if _is_gone(uid, info, deleted_uids):
                continue
            name = (info.get("name") or "").strip()
            pos = (info.get("position") or "").strip()
            emp_no = extract_emp_no(info)
            changed = False
            if name and u.name != name:
                u.name, changed = name, True
            if pos and u.title != pos:
                u.title, changed = pos, True
            if emp_no and u.emp_no != emp_no:
                u.emp_no, changed = emp_no, True
            stats["updated"] += int(changed)
    finally:
        if own:
            client.close()

    # 直属上级：取企微 direct_leader 第一位，且仅当该上级也已在本系统白名单中启用、未离职、不会形成环路时更新
    by_wx_active = {u.wecom_userid: u for u in targets if u.wecom_userid}
    changed_mgr: list[User] = []
    for u in targets:
        uid = u.wecom_userid
        info = infos.get(uid)
        if not info or _is_gone(uid, info, deleted_uids):
            continue
        leaders = [x for x in (info.get("direct_leader") or []) if x != uid]
        if not leaders:
            continue
        leader_uid = leaders[0]
        leader = by_wx_active.get(leader_uid)
        if not leader or _is_gone(leader_uid, infos.get(leader_uid), deleted_uids):
            continue
        if leader.id != u.manager_id and leader.id not in _descendants(db, u.id) | {u.id}:
            u.manager_id = leader.id
            db.flush()  # autoflush=False：立即可见，避免同批次双向互指形成环路
            stats["manager_set"] += 1
            changed_mgr.append(u)
    db.flush()
    from .lineops import reassign_user_requests

    for u in changed_mgr:  # 直属上级变了：名下行待审的续期 / 改归还日改派给新上级
        reassign_user_requests(db, u)

    # 离职 / 停用（仅 60111 已删除 或 status in (2, 5)；60011 无权查看不误停用）
    for u in targets:
        uid = u.wecom_userid
        if not _is_gone(uid, infos.get(uid), deleted_uids):
            continue
        b = offboard_blockers(db, u.id)
        if not any(b.values()):
            u.active = False
            stats["deactivated"] += 1
            continue
        stats["blocked"] += 1
        mgr = db.get(User, u.manager_id) if u.manager_id else None
        todo_targets = [mgr.id] if (mgr and mgr.active) else [a.id for a in users_with_role(db, "ADMIN")]
        for t in todo_targets:
            add_todo(db, t, "OFFBOARD", f"{u.name} 已在企业微信离职或停用：{blockers_text(b)}"[:250],
                     "user", u.id, dedupe=True)

    if no_priv:
        stats["out_of_scope"] = [f"{u.name}({u.username})" for u in no_priv[:20]]
        log.warning("wecom sync skipped %d users without privilege (60011): %s",
                    len(no_priv), ", ".join(stats["out_of_scope"]))
        names_txt = "、".join(u.name for u in no_priv[:5]) + ("等" if len(no_priv) > 5 else "")
        for a in users_with_role(db, "ADMIN"):
            add_todo(db, a.id, "SYNC_FAIL",
                     f"企微同步跳过 {len(no_priv)} 个无权读取的账号（请检查应用可见范围）：{names_txt}"[:200],
                     "job", 2, dedupe=True)
    else:
        close_todos(db, "job", 2, ("SYNC_FAIL",))

    db.flush()
    return stats


# ------------------------------------------------------------------ 通讯录目录查询与开通账号
def suggest_username(emp_no: str | None, userid: str, taken: set[str]) -> str:
    """为企微成员生成默认系统登录账号：优先工号，其次企微 UserID；冲突时自动加序号。"""
    candidates = [x.strip() for x in (emp_no or "", userid or "") if x and x.strip()]
    base = candidates[0] if candidates else "user"
    for cand in candidates:
        if cand not in taken:
            return cand[:64]
    i = 2
    while True:
        cand = f"{base[:58]}_{i}"
        if cand not in taken:
            return cand
        i += 1


def link_subordinates(db: Session, leader: User) -> int:
    """当某位上级新开通（或新绑定企微账号）时，自动回连此前已开通但尚未设置直属上级的企微下属。"""
    if not leader.active or not leader.wecom_userid:
        return 0
    sub_wx = list(db.scalars(select(WeComMember.userid).where(WeComMember.direct_leader == leader.wecom_userid)))
    if not sub_wx:
        return 0
    subs = list(db.scalars(select(User).where(
        User.active.is_(True), User.manager_id.is_(None), User.wecom_userid.in_(sub_wx), User.id != leader.id)))
    if not subs:
        return 0
    from .lineops import reassign_user_requests

    linked = 0
    for sub in subs:
        if leader.id in _descendants(db, sub.id) | {sub.id}:
            continue
        sub.manager_id = leader.id
        db.flush()
        reassign_user_requests(db, sub)
        linked += 1
    return linked


def _dept_descendants(depts: list[WeComDept]) -> dict[int, set[int]]:
    children: dict[int, list[int]] = {}
    for d in depts:
        children.setdefault(d.parent_id, []).append(d.id)
    memo: dict[int, set[int]] = {}

    def walk(did: int, visiting: set[int]) -> set[int]:
        if did in memo:
            return memo[did]
        res = {did}
        visiting.add(did)
        for cid in children.get(did, []):
            if cid not in visiting:
                res |= walk(cid, visiting)
        visiting.discard(did)
        memo[did] = res
        return res

    for d in depts:
        walk(d.id, set())
    return memo


def directory(db: Session, dept_id: int | None = None, include_children: bool = True,
              q: str = "", status_filter: str = "all", include_inactive: bool = False) -> dict:
    """读取缓存的企微部门树与成员列表，并标注每个成员在 RMLM 的开通状态与直属上级匹配结果。"""
    depts = list(db.scalars(select(WeComDept).order_by(WeComDept.sort_order.desc(), WeComDept.id.asc())))
    dept_by_id = {d.id: d for d in depts}
    sub_depts = _dept_descendants(depts)

    all_cached = list(db.scalars(select(WeComMember).order_by(WeComMember.name.asc(), WeComMember.userid.asc())))
    member_by_uid = {m.userid: m for m in all_cached}
    in_scope_members = [m for m in all_cached if m.in_scope]

    users = list(db.scalars(select(User)))
    user_by_wx = {u.wecom_userid: u for u in users if u.wecom_userid}
    taken_usernames = {u.username for u in users}

    active_scope = [m for m in in_scope_members if m.status in ACTIVE_STATUSES]

    def _m_depts(m: WeComMember) -> list[int]:
        ds = [int(x) for x in (m.dept_ids or []) if str(x).isdigit()]
        if not ds and m.main_dept_id:
            ds = [m.main_dept_id]
        return ds

    dept_out = []
    for d in depts:
        scope_ids = sub_depts.get(d.id, {d.id})
        hits = [m for m in active_scope if any(x in scope_ids for x in _m_depts(m))]
        unbound = sum(1 for m in hits if m.userid not in user_by_wx)
        dept_out.append({
            "id": d.id,
            "name": d.name,
            "parent_id": d.parent_id,
            "sort_order": d.sort_order,
            "member_count": len(hits),
            "unbound_count": unbound,
        })

    kw = (q or "").strip().lower()
    allowed_depts = None
    if dept_id is not None:
        allowed_depts = sub_depts.get(dept_id, {dept_id}) if include_children else {dept_id}

    members_out = []
    for m in in_scope_members:
        if not include_inactive and m.status not in ACTIVE_STATUSES:
            continue
        m_depts = _m_depts(m)
        if allowed_depts is not None and not any(x in allowed_depts for x in m_depts):
            continue
        u = user_by_wx.get(m.userid)
        provisioned = u is not None
        if status_filter == "unbound" and provisioned:
            continue
        if status_filter == "bound" and not provisioned:
            continue
        if kw:
            hay = " ".join(filter(None, [m.name, m.emp_no, m.userid, m.position, m.email,
                                         u.username if u else None])).lower()
            if kw not in hay:
                continue

        leader_uid = m.direct_leader
        leader_user = user_by_wx.get(leader_uid) if leader_uid else None
        leader_cached = member_by_uid.get(leader_uid) if leader_uid else None
        leader_name = (leader_user.name if leader_user else None) or (
            leader_cached.name if leader_cached else None) or leader_uid

        members_out.append({
            "userid": m.userid,
            "name": m.name,
            "emp_no": m.emp_no,
            "position": m.position,
            "email": m.email,
            "main_dept_id": m.main_dept_id,
            "dept_ids": m_depts,
            "dept_names": [dept_by_id[x].name for x in m_depts if x in dept_by_id],
            "direct_leader": leader_uid,
            "direct_leader_name": leader_name,
            "direct_leader_user_id": leader_user.id if (leader_user and leader_user.active) else None,
            "status": m.status,
            "provisioned": provisioned,
            "user_id": u.id if u else None,
            "username": u.username if u else None,
            "user_active": u.active if u else None,
            "suggested_username": u.username if u else suggest_username(m.emp_no, m.userid, taken_usernames),
        })

    jr = db.get(JobRun, JOB)
    return {
        "depts": dept_out,
        "members": members_out,
        "total_members": len(active_scope),
        "unbound_total": sum(1 for m in active_scope if m.userid not in user_by_wx),
        "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
    }


def provision_members(db: Session, userids: list[str], roles: list[str] | None = None,
                      password: str | None = None, username: str | None = None,
                      emp_no: str | None = None, title: str | None = None,
                      manager_id: int | None = None) -> dict:
    """从已缓存的企微通讯录中单人或批量开通系统账号，自动带入工号/岗位/UserID 并关联直属上级。"""
    uids = list(dict.fromkeys(x.strip() for x in userids if x and x.strip()))
    if not uids:
        raise BizError("请先选择要开通的企微成员")
    role_list = list(roles or ["USER"])
    bad = [r for r in role_list if r not in ROLES]
    if bad:
        raise BizError(f"角色不存在：{bad}")
    role_str = ",".join(sorted(set(role_list) | {"USER"}))
    single = len(uids) == 1

    members = {m.userid: m for m in db.scalars(select(WeComMember).where(WeComMember.userid.in_(uids)))}
    if single and uids[0] not in members:
        raise BizError("企微通讯录中未找到该成员，请先同步企微通讯录")

    existing_users = list(db.scalars(select(User)))
    by_wx = {u.wecom_userid: u for u in existing_users if u.wecom_userid}
    taken_usernames = {u.username for u in existing_users}

    if single and manager_id is not None:
        mgr = db.get(User, manager_id)
        if not mgr:
            raise BizError("直属上级不存在")

    raw_pw = (password or "").strip() or "Rmlm@123456"
    pw_hash = hash_password(raw_pw)

    created_pairs: list[tuple[User, WeComMember]] = []
    skipped = 0
    for uid in uids:
        m = members.get(uid)
        if m is None:
            skipped += 1
            continue
        if uid in by_wx:
            if single:
                raise BizError(f"{m.name} 已开通系统账号（{by_wx[uid].username}）")
            skipped += 1
            continue
        if m.status not in ACTIVE_STATUSES:
            if single:
                raise BizError(f"{m.name} 已在企业微信停用或离职，无法开通")
            skipped += 1
            continue

        use_emp_no = (emp_no.strip() if single and emp_no is not None else (m.emp_no or "")).strip() or None
        use_title = (title.strip() if single and title is not None else (m.position or "")).strip() or None
        if single and username and username.strip():
            use_username = username.strip()
            if use_username in taken_usernames:
                raise BizError("账号已存在")
        else:
            use_username = suggest_username(use_emp_no, m.userid, taken_usernames)
        taken_usernames.add(use_username)

        u = User(username=use_username, name=m.name, emp_no=use_emp_no, title=use_title,
                 roles=role_str, password_hash=pw_hash, must_change_pw=False,
                 wecom_userid=m.userid, active=True)
        db.add(u)
        by_wx[m.userid] = u
        created_pairs.append((u, m))

    if not created_pairs:
        raise BizError("所选人员均已开通或不可开通")

    db.flush()

    # 关联直属上级（支持同批次上下级同时开通）
    for u, m in created_pairs:
        if single and manager_id is not None:
            if manager_id == u.id or manager_id in _descendants(db, u.id):
                raise BizError("直属上级不能是本人或其下属")
            u.manager_id = manager_id
            db.flush()
            continue
        if m.direct_leader:
            leader = by_wx.get(m.direct_leader)
            if leader and leader.active and leader.id != u.id and leader.id not in _descendants(db, u.id):
                u.manager_id = leader.id
                db.flush()

    # 自动回连此前已开通但尚未设置直属上级的企微下属
    linked_total = 0
    for u, _ in created_pairs:
        linked_total += link_subordinates(db, u)

    from ..api.serial import user_out

    return {
        "created": len(created_pairs),
        "skipped": skipped,
        "linked_subordinates": linked_total,
        "initial_password": raw_pw,
        "users": [user_out(u, db) for u, _ in created_pairs],
    }


def status(db: Session) -> dict:
    jr = db.get(JobRun, JOB)
    dept_count = len(list(db.scalars(select(WeComDept.id))))
    in_scope_active = list(db.scalars(select(WeComMember.userid).where(
        WeComMember.in_scope.is_(True), WeComMember.status.in_(ACTIVE_STATUSES))))
    bound_wx = {x for x in db.scalars(select(User.wecom_userid).where(User.wecom_userid.is_not(None)))}
    unbound_count = sum(1 for uid in in_scope_active if uid not in bound_wx)
    return {"configured": settings.wecom_enabled,
            "sync_depts": settings.wecom_sync_depts,
            "sync_tags": settings.wecom_sync_tags,
            "dept_count": dept_count,
            "member_count": len(in_scope_active),
            "unbound_count": unbound_count,
            "last_run_at": jr.last_run_at.isoformat(sep=" ", timespec="seconds") if jr and jr.last_run_at else None,
            "last_result": json.loads(jr.last_result) if jr and jr.last_result else None}


def run_sync(db: Session, client: WeComClient | None = None) -> dict:
    stats = sync_contacts(db, client)
    jr = db.get(JobRun, JOB) or JobRun(name=JOB)
    db.add(jr)
    jr.last_run_at = clock.now()
    jr.last_result = json.dumps(stats, ensure_ascii=False)
    db.flush()
    return stats


def daily_sync(db: Session) -> dict | None:
    if not settings.wecom_enabled:
        return None
    try:
        with db.begin_nested():
            return run_sync(db)
    except Exception as e:  # noqa: BLE001
        log.exception("wecom contact sync failed")
        for a in users_with_role(db, "ADMIN"):
            add_todo(db, a.id, "SYNC_FAIL", f"企业微信通讯录同步失败：{str(e)[:160]}", "job", 0, dedupe=True)
        return {"error": str(e)[:200]}

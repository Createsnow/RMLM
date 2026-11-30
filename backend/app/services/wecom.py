"""企业微信对接：身份登录、通讯录同步、消息推送。

按业务蓝图，企微承担四件事：
1. 身份登录：手机端用网页授权（snsapi_base）免密登录，经手人身份以企微 UserID 为准；
2. 入口：应用主页设为 {RMLM_PUBLIC_URL}/，挂在企微工作台；点开就是 RMLM 网页（手机 / 电脑企微都可用），前端按屏幕宽度自动选界面；
3. 通讯录：精准白名单同步——仅同步本系统已开通账号的姓名、职务、直属上级与离职状态，绝不自动扩员（离职且名下有结存的先派待办）；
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
from ..models import JobRun, LedgerLine, Todo, User
from . import ledger
from .common import add_todo, close_todos, users_with_role

log = logging.getLogger("rmlm.wecom")

JOB = "wecom_contacts"
MAX_TRIES = 3
TOKEN_ERRORS = {40014, 42001}  # access_token 无效 / 过期
API_FORBIDDEN = 48002  # 该 Secret 无权调用此接口
NO_PRIVILEGE = 60011  # 无权读取该成员（通常因不在应用可见范围内）
USER_NOT_FOUND = 60111  # 成员在企业微信中不存在（已删除）
STATUS_ACTIVE, STATUS_DISABLED, STATUS_UNACTIVATED, STATUS_QUIT = 1, 2, 4, 5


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
        self.http = httpx.Client(timeout=15, transport=transport)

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
            raise WeComError(f"企业微信接口错误 {code}：{data.get('errmsg')}", code)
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

    # -- 通讯录（只读；有通讯录同步 Secret 用它，没有用应用 Secret）--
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
    return {"url": make_client().authorize_url(redirect, state), "state": state}


def login_by_code(db: Session, code: str) -> User:
    client = make_client()
    try:
        userid = client.user_by_code(code)
    except WeComError as e:
        raise BizError(f"企业微信登录失败：{e}", 401)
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


def _collect_whitelist_candidates(client: WeComClient, dept_ids: list[int], tag_ids: list[int],
                                  exclude: set[str]) -> list[str]:
    """仅从显式配置的小范围部门 / 标签中读取候选 UserID（用于绑定未填 UserID 的已有白名单账号）。"""
    depts: set[int] = set()
    uids: list[str] = []
    for tid in tag_ids:
        t_users, t_parties = client.tag_users(tid)
        uids.extend(t_users)
        for pid in t_parties:
            depts |= client.department_ids(pid)
    for did in dept_ids:
        depts |= client.department_ids(did)
    if depts:
        uids.extend(client.user_ids(depts))
    return [uid for uid in dict.fromkeys(uids) if uid not in exclude]


def _bind_unbound_users(client: WeComClient, users: list[User], infos: dict[str, dict],
                        used_wx: set[str]) -> int:
    """按唯一姓名自动绑定系统里已开通但尚未填企微 UserID 的账号；绝不自动新建账号。"""
    if not (settings.wecom_sync_depts or settings.wecom_sync_tags):
        return 0
    name_count: dict[str, int] = {}
    for u in users:
        if u.active and not u.wecom_userid:
            name_count[u.name] = name_count.get(u.name, 0) + 1
    by_name = {u.name: u for u in users if u.active and not u.wecom_userid and name_count[u.name] == 1}
    if not by_name:
        return 0

    cand_uids = _collect_whitelist_candidates(client, settings.wecom_sync_depts, settings.wecom_sync_tags, used_wx)
    if not cand_uids:
        return 0

    candidates: list[tuple[str, dict, str]] = []
    wx_name_count: dict[str, int] = {}
    for uid in cand_uids:
        flag, info = _fetch_user(client, uid)
        if flag != "OK" or info is None:
            continue
        if int(info.get("status") or STATUS_ACTIVE) not in (STATUS_ACTIVE, STATUS_UNACTIVATED):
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
        infos[uid] = info
        bound += 1
    return bound


def _is_gone(uid: str, info: dict | None, deleted_uids: set[str]) -> bool:
    if uid in deleted_uids:
        return True
    return info is not None and int(info.get("status") or STATUS_ACTIVE) in (STATUS_DISABLED, STATUS_QUIT)


def sync_contacts(db: Session, client: WeComClient | None = None) -> dict:
    """精准白名单同步：仅同步本系统已开通账号的企微信息与离职状态，绝不自动扩员。

    - 默认不扫描全公司部门，只按系统内启用且已填企微 UserID 的账号逐个向企微核对（姓名、岗位、直属上级、在职状态）；
    - 若额外配置了 WECOM_SYNC_DEPTS / WECOM_SYNC_TAGS 白名单，同步时会对系统里尚未填 UserID 的已有账号按唯一姓名自动绑定；
    - 直属上级仅在“该上级也已在本系统开通且未离职、且不形成环路”时更新；
    - 仅当企微明确返回禁用/离职（status 2/5）或账号已删除（60111）时触发离职清零检查；
      返回无权读取（60011）时只跳过并提醒管理员，不误判为离职停用。
    """
    own = client is None
    client = client or make_client()
    stats: dict = {"checked": 0, "bound": 0, "updated": 0, "manager_set": 0, "deactivated": 0,
                   "blocked": 0, "skipped": 0, "out_of_scope": []}
    users = list(db.scalars(select(User)))
    used_wx = {u.wecom_userid for u in users if u.wecom_userid}
    infos: dict[str, dict] = {}
    deleted_uids: set[str] = set()
    no_priv: list[User] = []

    try:
        stats["bound"] = _bind_unbound_users(client, users, infos, used_wx)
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
                continue
            assert info is not None
            infos[uid] = info
            if _is_gone(uid, info, deleted_uids):
                continue
            name = (info.get("name") or "").strip()
            pos = (info.get("position") or "").strip()
            changed = False
            if name and u.name != name:
                u.name, changed = name, True
            if pos and u.title != pos:
                u.title, changed = pos, True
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


def status(db: Session) -> dict:
    jr = db.get(JobRun, JOB)
    return {"configured": settings.wecom_enabled,
            "sync_depts": settings.wecom_sync_depts,
            "sync_tags": settings.wecom_sync_tags,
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

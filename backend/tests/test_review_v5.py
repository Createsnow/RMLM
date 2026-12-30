"""第五轮回归：登录与权限、定时任务单步失败不连坐、开单数量上限。"""
import asyncio
from datetime import datetime, timedelta

import pytest

from app.core import clock
from app import db as dbmod
from app.core.config import check_jwt_secret, settings
from app.db.models import Todo, User
from app.modules.erp import api as erp
from app.modules.ops.services import jobs

from .conftest import PW
from .helpers import erp_doc, issue, make_req


def _login(org, username, password):
    return org.c.post("/api/auth/login", json={"username": username, "password": password})


def _h(token):
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------------ 6 不强制改密码（2026-11-26 业务确认），可随时自己改
def test_initial_or_reset_password_not_forced_to_change(org, ref):
    org.ok(org.post("admin", "/api/users", {"username": "newbie", "name": "新人", "emp_no": "50999", "manager_id": ref.user("lead_a")}))
    tok = org.ok(_login(org, "newbie", "adt#50999"))["token"]
    # 无工号时默认密码退回 adt#+账号
    org.ok(org.post("admin", "/api/users", {"username": "noemp", "name": "无工号新人", "manager_id": ref.user("lead_a")}))
    assert _login(org, "noemp", "adt#noemp").status_code == 200
    assert "must_change_pw" not in org.c.get("/api/auth/me", headers=_h(tok)).json()
    assert org.c.get("/api/lines", headers=_h(tok)).status_code == 200  # 初始密码登录后各功能直接可用
    # 管理员重置密码后同样不强制
    body = {"username": "newbie", "name": "新人", "manager_id": ref.user("lead_a"), "roles": ["USER"],
            "password": "Reset#2026x"}
    org.ok(org.c.put(f"/api/users/{ref.user('newbie')}", json=body, headers=org._h("admin")))
    tok = org.ok(_login(org, "newbie", "Reset#2026x"))["token"]
    assert org.c.get("/api/lines", headers=_h(tok)).status_code == 200
    # 本人随时可改：改完换发新凭证，旧凭证失效
    r = org.c.post("/api/auth/password", headers=_h(tok), json={"old": "Reset#2026x", "new": "NewPassw0rd!"})
    new_tok = r.json()["token"]
    assert org.c.get("/api/lines", headers=_h(new_tok)).status_code == 200
    assert org.c.get("/api/lines", headers=_h(tok)).status_code == 401


# ------------------------------------------------------------------ 7 不做输错锁定（2026-11-26 业务确认取消）
def test_no_lockout_after_repeated_failures(org):
    for _ in range(10):
        r = _login(org, "a1", "wrong")
        assert r.status_code == 401 and "锁定" not in r.json()["detail"]
    assert _login(org, "a1", PW).status_code == 200


# ------------------------------------------------------------------ 8 照片：只能引用本人上传的；查看要有权限
def test_cannot_attach_someone_elses_photo(org, ref):
    l1 = issue(org, ref, who="a1", qty=10)
    p = org.photo("b1")
    r = org.post("a1", f"/api/lines/{l1['id']}/consume", {"qty": 1, "dest": "D02", "photos": [p]})
    assert r.status_code == 400 and "本人" in r.json()["detail"]


def test_photo_visible_only_to_uploader_or_line_viewers(org, ref):
    l1 = issue(org, ref, who="a1", qty=10)
    pid = org.ok(org.get("a1", f"/api/lines/{l1['id']}"))["events"][0]["photos"][0]
    for who, code in (("a1", 200), ("a2", 200), ("lead_a", 200), ("keeper", 200), ("b1", 403)):
        assert org.get(who, f"/api/photos/{pid}").status_code == code, who
    own = org.photo("b1")  # 还没挂到任何事件上的照片：只有上传人能看
    assert org.get("b1", f"/api/photos/{own}").status_code == 200
    assert org.get("a1", f"/api/photos/{own}").status_code == 403


# ------------------------------------------------------------------ 9 改密码 / 重置密码后旧凭证失效
def test_old_token_invalid_after_password_change_or_reset(org, ref):
    old = org.login("a1")
    r = org.c.post("/api/auth/password", headers=_h(old), json={"old": PW, "new": "Another0ne!"})
    new = r.json()["token"]
    assert org.c.get("/api/auth/me", headers=_h(old)).status_code == 401
    assert org.c.get("/api/auth/me", headers=_h(new)).status_code == 200
    b1_old = org.login("b1")
    b1 = org.ok(org.get("admin", f"/api/users?q=b1"))[0]
    org.ok(org.c.put(f"/api/users/{b1['id']}", headers=_h(org.login("admin")),
                     json={"username": "b1", "name": b1["name"], "manager_id": b1["manager_id"], "roles": b1["roles"],
                           "password": "Reset0000!", "active": True}))
    assert org.c.get("/api/auth/me", headers=_h(b1_old)).status_code == 401


# ------------------------------------------------------------------ 11 登录凭证签名密钥不能是默认值 / 太短
@pytest.mark.parametrize("secret", ["", "dev-secret-change-me", "请改成一串随机字符", "short"])
def test_weak_jwt_secret_rejected(secret):
    with pytest.raises(RuntimeError):
        check_jwt_secret(secret)


def test_strong_jwt_secret_accepted():
    check_jwt_secret("k3Jx9vQ2mZr8LpT4wYb7NcF1")


# ------------------------------------------------------------------ 13 定时任务：一步失败不影响其他步骤
def test_tick_step_failure_does_not_roll_back_other_steps(org, ref, monkeypatch):
    issue(org, ref, qty=10)
    req = make_req(org, ref)  # 待审核申请，4 小时后应提醒
    clock.set_now(clock.now() + timedelta(hours=5))

    def boom(db):
        raise RuntimeError("模拟自动绑定出错")

    monkeypatch.setattr(erp, "auto_bind", boom)
    async def _run_tick():
        async with dbmod.SessionLocal() as db:
            res = await jobs.tick(db)
            await db.commit()
            return res

    out = asyncio.run(_run_tick())
    assert "error" in str(out["quarter_hour"]["auto_bound"])
    assert out["quarter_hour"]["remind"] == 1 and "daily" in out

    async def _verify():
        async with dbmod.SessionLocal() as db:
            from sqlalchemy import select
            from app.db.models import Requisition
            from app.platform.common import get_job

            fails = list((await db.scalars(select(Todo).where(Todo.kind == "JOB_FAIL"))).all())
            assert fails and "自动生成领用行" in fails[0].title
            assert (await get_job(db, "daily")).last_key == clock.today().isoformat()
            assert (await db.get(Requisition, req["id"])).escalation == 1

    asyncio.run(_verify())


# ------------------------------------------------------------------ 14 分批开单以申请数量为上限
def test_issue_limit_is_requested_quantity(org, ref):
    req = make_req(org, ref, qty=10)
    org.ok(org.post("lead_a", f"/api/requisitions/{req['id']}/decide", {"approve": True}))
    org.ok(org.post("keeper", f"/api/requisitions/{req['id']}/issue-claim"))
    item = req["items"][0]["id"]
    too_much = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 12}])
    r = org.post("keeper", "/api/erp/bind", {
        "req_item_id": item, "erp_line_id": too_much["lines"][0]["id"], "expected_qty": too_much["lines"][0]["qty"],
    })
    assert r.status_code == 400
    ok = erp_doc(org, "LL", [{"material_code": "M-CABLE", "qty": 10}])
    stale = {"req_item_id": item, "erp_line_id": ok["lines"][0]["id"], "expected_qty": "9"}
    for route, payload in [("bind", stale), ("bind-batch", {"items": [stale]})]:
        failed = org.post("keeper", f"/api/erp/{route}", payload)
        assert failed.status_code == 400 and "重新选单" in failed.text
    org.ok(org.post("keeper", "/api/erp/bind", {
        "req_item_id": item, "erp_line_id": ok["lines"][0]["id"], "expected_qty": ok["lines"][0]["qty"],
    }))


def test_tokens_missing_version_or_method_are_rejected(org):
    """缺少凭证版本或登录方式时不能登录或续期。"""
    import time

    import jwt
    from sqlalchemy import select

    async def _uid():
        async with dbmod.SessionLocal() as db:
            return await db.scalar(select(User.id).where(User.username == "a1"))

    now = int(time.time())
    payload = {"sub": str(asyncio.run(_uid())), "iat": now, "exp": now + 3600, "m": "pw", "v": 0}
    for missing in ("v", "m"):
        token = jwt.encode({k: v for k, v in payload.items() if k != missing}, settings.jwt_secret, algorithm="HS256")
        assert org.c.get("/api/lines", headers=_h(token)).status_code == 401

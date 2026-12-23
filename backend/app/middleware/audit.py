"""写操作审计留痕、企微待办响应头与登录令牌滑动续期中间件。"""
import json
import logging

from fastapi import Request
import jwt

from .. import db as dbmod
from ..core.config import settings
from ..core.security import RENEW_HEADER
from ..db.models import AuditLog
from ..platform.wecom import WECOM_TODOS_HEADER, begin_request_todos, end_request_todos

log = logging.getLogger("rmlm")
SENSITIVE = {"password", "old", "new", "code", "confirm_token"}


async def audit_middleware(request: Request, call_next):
    body_text = None
    if request.method in ("POST", "PUT", "DELETE", "PATCH") and request.url.path.startswith("/api/"):
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("application/json"):
            raw = await request.body()
            try:
                data = json.loads(raw or b"{}")
                if isinstance(data, dict):
                    data = {k: ("***" if k in SENSITIVE else v) for k, v in data.items()}
                body_text = json.dumps(data, ensure_ascii=False)[:4000]
            except ValueError:
                body_text = raw[:4000].decode(errors="replace")
        elif ctype.startswith("multipart/"):
            body_text = "(文件上传)"
    ua = (request.headers.get("user-agent") or "").lower()
    in_wecom = "wxwork" in ua or request.headers.get("x-wecom-client") == "1"
    todo_bucket, todo_tok = begin_request_todos(in_wecom=in_wecom)
    try:
        response = await call_next(request)
    finally:
        end_request_todos(todo_tok)
    if todo_bucket and response.status_code < 400:
        response.headers[WECOM_TODOS_HEADER] = ",".join(str(i) for i in dict.fromkeys(todo_bucket))
    new_token = getattr(request.state, "new_token", None)
    if new_token:
        response.headers[RENEW_HEADER] = new_token
    if request.method in ("POST", "PUT", "DELETE", "PATCH") and request.url.path.startswith("/api/"):
        uid = None
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            try:
                uid = int(jwt.decode(auth[7:], settings.jwt_secret, algorithms=["HS256"])["sub"])
            except Exception:
                uid = None
        try:
            async with dbmod.SessionLocal() as db:
                db.add(
                    AuditLog(
                        user_id=uid,
                        method=request.method,
                        path=str(request.url.path)[:255],
                        status=response.status_code,
                        body=body_text,
                        ip=request.client.host if request.client else None,
                    )
                )
                await db.commit()
        except Exception:  # 审计失败不影响业务
            log.exception("audit log failed")
    return response

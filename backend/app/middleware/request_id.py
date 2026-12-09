"""请求 ID（X-Request-ID）追踪中间件。"""
from contextvars import ContextVar
import uuid

from fastapi import Request

REQUEST_ID_HEADER = "X-Request-ID"
_request_id_var: ContextVar[str] = ContextVar("rmlm_request_id", default="")


def get_request_id() -> str:
    return _request_id_var.get()


async def request_id_middleware(request: Request, call_next):
    rid = (request.headers.get(REQUEST_ID_HEADER) or "").strip()[:64] or uuid.uuid4().hex
    tok = _request_id_var.set(rid)
    request.state.request_id = rid
    try:
        response = await call_next(request)
    finally:
        _request_id_var.reset(tok)
    response.headers[REQUEST_ID_HEADER] = rid
    return response

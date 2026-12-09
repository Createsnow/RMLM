"""跨业务域共用的纯只读基础查询（L1），用于消除平级服务模块之间的循环引用。"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import ErpLine, LedgerLine, ReqItem, Requisition
from .common import D, kv_get, kv_list, kv_set, period_of

PERIOD_CLOSE_PREFIX = "period_close:"


def period_closed(db: Session, d: date | datetime) -> bool:
    """指定日期所属月份是否已在中台关账。"""
    pc = kv_get(db, f"{PERIOD_CLOSE_PREFIX}{period_of(d)}")
    return bool(isinstance(pc, dict) and pc.get("closed"))


def list_period_closes(db: Session) -> dict[str, dict]:
    """返回全部关账记录，映射为 {YYYY-MM: {"period", "closed", "closed_by", "closed_at"}}。"""
    return {k: v for k, v in kv_list(db, PERIOD_CLOSE_PREFIX).items() if isinstance(v, dict)}


def set_period_close(
    db: Session,
    period: str,
    *,
    closed: bool = True,
    closed_by: int | None = None,
    closed_at: datetime | None = None,
) -> dict:
    """写入或更新指定月份的中台关账状态（存储于 sys_setting key = period_close:YYYY-MM）。"""
    data = {
        "period": period,
        "closed": bool(closed),
        "closed_by": closed_by,
        "closed_at": closed_at.isoformat(sep=" ") if closed_at else None,
    }
    kv_set(db, f"{PERIOD_CLOSE_PREFIX}{period}", data, updated_by=closed_by)
    return data


def issued_qty(db: Session, item: ReqItem) -> Decimal:
    """申请明细已开单数量：绑定到的金蝶领料单行数量合计（一单行多码拆分行只计一次）。"""
    erp_ids = set(
        db.scalars(
            select(LedgerLine.erp_line_id).where(
                LedgerLine.req_item_id == item.id,
                LedgerLine.level == 1,
                LedgerLine.erp_line_id.is_not(None),
            )
        )
    )
    return sum((D(db.get(ErpLine, i).qty) for i in erp_ids), D(0))


def req_issue_done(db: Session, req: Requisition) -> bool:
    """申请是否已完成开单（非审核通过状态，或每项物料绑定的金蝶单合计均已开够）。"""
    if req.status != "APPROVED":
        return True
    return all(issued_qty(db, it) >= D(it.qty) for it in req.items)


DICT_CHANGES_KEY = "dict_changes"


def dict_changes_store(db: Session) -> dict:
    """读取数据字典变更申请存储（落库 sys_setting key = dict_changes）。"""
    raw = kv_get(db, DICT_CHANGES_KEY)
    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        return {"seq": int(raw.get("seq") or 0), "items": list(raw["items"])}
    return {"seq": 0, "items": []}

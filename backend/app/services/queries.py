"""跨业务域共用的纯只读基础查询（L1），用于消除平级服务模块之间的循环引用。"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ErpLine, LedgerLine, PeriodClose, ReqItem, Requisition
from .common import D, period_of


def period_closed(db: Session, d: date | datetime) -> bool:
    """指定日期所属月份是否已在中台关账。"""
    pc = db.get(PeriodClose, period_of(d))
    return bool(pc and pc.closed)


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

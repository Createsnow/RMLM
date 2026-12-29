"""同状态领用行批量登记去向。一次请求共用事务，各行分别记事件、照片及待办。"""
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from ....api.serial import check_photos
from ....core.dicts import OUT_DESTS
from ....core.errors import BizError, forbid
from ....db.models import LedgerLine, User
from ....platform.common import D
from ....platform.hooks import emit_line_changed
from ....platform.policies import visible_user_ids
from . import ledger, lineops

RecordId = Annotated[int, Field(gt=0, le=2_147_483_647)]


class DestinationItem(BaseModel, extra="forbid"):
    line_id: RecordId
    status: str
    status_branch: str
    holder_id: RecordId
    balance: Decimal
    qty: Decimal | None = None
    photos: list[RecordId] = Field(default_factory=list)


class BatchDestinationIn(BaseModel, extra="forbid"):
    action: Literal["consume", "return", "scrap", "hold", "out", "move", "transfer"]
    items: list[DestinationItem]
    dest: str | None = None
    is_loss: bool = False
    loss_reason: str | None = None
    note: str | None = None
    ship_no: str | None = None
    location_id: RecordId | None = None
    reason: str | None = None
    box: str | None = None
    location_text: str | None = None
    to_user_id: RecordId | None = None
    external_name: str | None = None


async def _locked_lines(db: AsyncSession, user: User, items: list[DestinationItem]) -> dict[int, LedgerLine]:
    if len(items) < 2:
        raise BizError("批量登记去向请至少选择 2 行")
    ids = set()
    for index, item in enumerate(items, 1):
        if item.line_id in ids:
            raise BizError(f"第 {index} 行重复选择了同一领用行")
        ids.add(item.line_id)

    # 与台账列表使用相同可见范围。按主键顺序锁定全部目标，避免相反勾选顺序引起交叉等待。
    query = select(LedgerLine).options(noload(LedgerLine.events)).where(LedgerLine.id.in_(ids))
    visible = await visible_user_ids(db, user)
    if visible is not None:
        query = query.where(LedgerLine.holder_id.in_(visible) | LedgerLine.user_id.in_(visible))
    lines = await db.scalars(query.order_by(LedgerLine.id).with_for_update().execution_options(populate_existing=True))
    by_id = {line.id: line for line in lines}
    for index, item in enumerate(items, 1):
        if item.line_id not in by_id:
            raise forbid(f"第 {index} 行不存在或无权查看，请刷新台账")
    return by_id


async def _check_snapshot(
    db: AsyncSession, line: LedgerLine, calc: ledger.Calc, item: DestinationItem, body: BatchDestinationIn,
) -> None:
    status = ledger.status_of(line, calc)
    if line.locked or status not in ("S1", "S2", "S3", "S4", "S5"):
        raise BizError("仅可办理已签收、有结存且未锁定的在制物料")
    if any(e.etype == "TRANSFER_REQ" and e.status == "PENDING" for e in calc.events):
        raise BizError("存在待确认转交，请单独处理")
    if line.holder_id != item.holder_id or calc.balance != item.balance:
        raise BizError("持有人或结存已变化，请刷新台账后重新核对")

    # 对齐台账状态列的优先级。超期覆盖待填实验，待填实验覆盖外出中。
    branch = "normal"
    if status != "S5" and lineops.pending_lab_ids(calc.events):
        branch = "lab"
    elif status == "S3" and await lineops.out_dest(db, line, calc.events):
        branch = "out"
    if (status, branch) != (item.status, item.status_branch):
        raise BizError("状态已变化，请刷新台账后重新选择")
    first = body.items[0]
    if (status, branch) != (first.status, first.status_branch):
        raise BizError("仅可批量办理相同状态的物料行")
    if body.action in ("consume", "return", "scrap"):
        if item.qty is None or item.qty <= 0 or item.qty > calc.balance:
            raise BizError("数量必须大于 0 且不能超过当前结存")
        if item.qty != D(item.qty):
            raise BizError("数量最多保留 3 位小数")


async def _apply(
    db: AsyncSession, user: User, line: LedgerLine, item: DestinationItem, body: BatchDestinationIn,
) -> None:
    # 不拼接或共享照片。单行服务继续负责代录鉴权、必填项、流转留痕与通知。
    photos = await check_photos(db, item.photos, user)
    if body.action == "consume":
        await lineops.consume(db, line, user, item.qty, body.dest, body.is_loss, body.loss_reason, body.note,
                              photos, ship_no=body.ship_no, location_id=body.location_id)
    elif body.action == "return":
        await lineops.return_(db, line, user, item.qty, body.note, photos)
    elif body.action == "scrap":
        # 残料清零会忽略输入数量，批量仅允许整件报废退仓。
        await lineops.scrap(db, line, user, "WHOLE", item.qty, body.reason, body.box, body.note, photos)
    elif body.action == "hold":
        if item.status == "S3" or body.dest not in (None, "D04"):
            raise BizError("WIP 暂存仅可选择固定库位，已暂存或外出的行请使用更新位置")
        await lineops.hold(db, line, user, body.location_id, body.note, photos, dest="D04")
    elif body.action == "out":
        if body.dest not in OUT_DESTS:
            raise BizError("外出登记请选择委外加工或展会 / 出差")
        await lineops.hold(db, line, user, None, body.note, photos, dest=body.dest, location_text=body.location_text)
    elif body.action == "move":
        if body.location_id and (body.location_text or "").strip():
            raise BizError("固定库位与临时位置只能选择一项")
        await lineops.move(db, line, user, body.location_id, body.note, photos, location_text=body.location_text)
    elif body.action == "transfer":
        external = (body.external_name or "").strip()
        if body.to_user_id and external:
            raise BizError("受让账号和外部受让人只能选择一项")
        if len(body.reason or "") > 255:
            raise BizError("转交原因最多 255 个字")
        if len(f"外部受让待认领：{line.code} → {external}") > 255:
            raise BizError("外部受让人信息过长，请精简姓名与单位")
        await lineops.transfer_request(db, line, user, body.to_user_id, body.reason or "", external)
    await emit_line_changed(db, line)


async def register(db: AsyncSession, user: User, body: BatchDestinationIn) -> None:
    if user.clearance_only and body.action not in ("return", "transfer"):
        raise forbid("离职清零期间仅可批量退库或转交本人持有的物料")
    by_id = await _locked_lines(db, user, body.items)
    calcs = await ledger.load(db, list(by_id.values()), lock=True)
    for index, item in enumerate(body.items, 1):
        line = by_id[item.line_id]
        try:
            await _check_snapshot(db, line, calcs[line.id], item, body)
            await _apply(db, user, line, item, body)
        except BizError as exc:
            # 保留原错误状态，让 get_db 对整个请求回滚，行号对应提交时的勾选顺序。
            raise BizError(f"第 {index} 行（{line.code}）：{exc.detail}", exc.status_code) from exc

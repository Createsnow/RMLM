"""平台公共工具：精度转换、单据序列、字典查询、SysSetting 键值读写、任务状态与待办通知。"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import json

from sqlalchemy import and_, case, delete, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..core import clock
from ..db.models import DictItem, Sequence, SysSetting, Todo, User
from .hooks import (
    emit_todo_created,
    emit_todos_closed,
    emit_todos_created,
    emit_todos_deleted,
    prepare_todos_bulk,
)


_Q3 = Decimal("0.001")
_ZERO = Decimal("0.000")


def D(v) -> Decimal:
    """统一数量精度（3 位小数）。"""
    if not v:
        return _ZERO
    if type(v) is Decimal:
        return v.quantize(_Q3)
    return Decimal(str(v)).quantize(_Q3)


def qs(v) -> str:
    """数量转文本：去掉多余的 0（20.000 → 20，13.500 → 13.5）。"""
    d = D(v)
    if not d:
        return "0"
    t = format(d.normalize(), "f")
    return "0" if t in ("-0", "") else t


async def next_seq(db: AsyncSession, name: str) -> int:
    row = (await db.execute(select(Sequence).where(Sequence.name == name).with_for_update())).scalar_one_or_none()
    if row is None:
        row = Sequence(name=name, value=0)
        db.add(row)
        await db.flush()
    row.value += 1
    await db.flush()
    return row.value


async def new_code(db: AsyncSession) -> str:
    """本系统发的临时物料码（未配置仓储接口时使用）。"""
    return f"RM{await next_seq(db, 'code'):08d}"


async def new_line_no(db: AsyncSession) -> str:
    """签收前的领用行内部编号（已接仓储时用；签收扫码后换成仓储条码）。"""
    return f"LN{await next_seq(db, 'line'):08d}"


async def new_no(db: AsyncSession, prefix: str) -> str:
    day = clock.today().strftime("%Y%m%d")
    return f"{prefix}-{day}-{await next_seq(db, prefix + day):04d}"


def period_of(d: date | datetime) -> str:
    return d.strftime("%Y-%m")


def quarter_of(d: date | datetime) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    import calendar

    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


async def dict_codes(db: AsyncSession, dict_type: str, active_only: bool = True) -> dict[str, str]:
    q = select(DictItem).where(DictItem.dict_type == dict_type)
    if active_only:
        q = q.where(DictItem.active.is_(True))
    return {d.code: d.name for d in (await db.scalars(q)).all()}


# ------------------------------------------------------------------ 统一键值与定时任务状态（sys_setting）
JOB_PREFIX = "job:"


async def kv_get(db: AsyncSession, key: str, default=None):
    """读取 sys_setting 中以 JSON 存储的值；不存在或解析失败返回 default。"""
    row = await db.get(SysSetting, key)
    if row is None or not row.value:
        return default
    try:
        return json.loads(row.value)
    except ValueError:
        return default


async def kv_set(db: AsyncSession, key: str, value, *, updated_by: int | None = None) -> SysSetting:
    """将 JSON 可序列化值写入 sys_setting（有则更新，无则新建）。"""
    return await setting_set(db, key, json.dumps(value, ensure_ascii=False), updated_by=updated_by)


async def setting_set(db: AsyncSession, key: str, raw_value: str, *, updated_by: int | None = None) -> SysSetting:
    """将原始字符串值写入 sys_setting（统一收口 sys_setting 写入入口）。"""
    now = clock.now()
    row = await db.get(SysSetting, key)
    if row is None:
        row = SysSetting(key=key, value=raw_value, updated_by=updated_by, updated_at=now)
        db.add(row)
    else:
        row.value = raw_value
        row.updated_by = updated_by
        row.updated_at = now
    await db.flush()
    return row


async def kv_list(db: AsyncSession, prefix: str) -> dict[str, object]:
    """按前缀读取 sys_setting 中的 JSON 值，返回 {去掉前缀后的子键: 反序列化值}。"""
    out: dict[str, object] = {}
    rows = (await db.scalars(select(SysSetting).where(SysSetting.key.like(f"{prefix}%")).order_by(SysSetting.key))).all()
    for row in rows:
        sub = row.key[len(prefix):]
        try:
            out[sub] = json.loads(row.value) if row.value else None
        except ValueError:
            continue
    return out


@dataclass
class JobState:
    """定时任务与外部同步任务的运行状态 / 增量水位（落库 sys_setting，key = job:<name>）。"""
    name: str
    last_run_at: datetime | None = None
    last_key: str | None = None
    last_result: str | None = None


async def get_job(db: AsyncSession, name: str) -> JobState | None:
    data = await kv_get(db, f"{JOB_PREFIX}{name}")
    if not isinstance(data, dict):
        return None
    raw_at = data.get("last_run_at")
    last_run_at = None
    if isinstance(raw_at, str) and raw_at:
        try:
            last_run_at = datetime.fromisoformat(raw_at)
        except ValueError:
            last_run_at = None
    return JobState(
        name=name,
        last_run_at=last_run_at,
        last_key=data.get("last_key"),
        last_result=data.get("last_result"),
    )


async def put_job(db: AsyncSession, jr: JobState) -> JobState:
    await kv_set(
        db,
        f"{JOB_PREFIX}{jr.name}",
        {
            "last_run_at": jr.last_run_at.isoformat() if jr.last_run_at else None,
            "last_key": jr.last_key,
            "last_result": jr.last_result,
        },
    )
    return jr


async def save_job(
    db: AsyncSession,
    name: str,
    *,
    last_run_at: datetime | None = None,
    last_key: str | None = None,
    last_result: str | None = None,
) -> JobState:
    cur = await get_job(db, name) or JobState(name=name)
    if last_run_at is not None:
        cur.last_run_at = last_run_at
    if last_key is not None:
        cur.last_key = last_key
    if last_result is not None:
        cur.last_result = last_result
    return await put_job(db, cur)


# ------------------------------------------------------------------ 待办与通知
async def add_todo(
    db: AsyncSession,
    user_id: int,
    kind: str,
    title: str,
    ref_type: str | None = None,
    ref_id: int | None = None,
    due_hours: float | None = None,
    due_at: datetime | None = None,
    notice: bool = False,
    level: int = 1,
    parent_id: int | None = None,
    dedupe: bool = False,
    created_at: datetime | None = None,
) -> Todo | None:
    if dedupe:
        exists = await db.scalar(
            select(Todo.id).where(
                Todo.user_id == user_id, Todo.kind == kind, Todo.ref_type == ref_type,
                Todo.ref_id == ref_id, Todo.state == "OPEN",
            ).limit(1)
        )
        if exists:
            return None
    if due_at is None and due_hours is not None:
        due_at = clock.now() + timedelta(hours=due_hours)
    t = Todo(
        user_id=user_id, kind=kind, title=title, ref_type=ref_type, ref_id=ref_id,
        due_at=due_at, is_notice=notice, level=level, parent_id=parent_id,
        created_at=created_at or clock.now(),
    )
    db.add(t)
    await db.flush()
    await emit_todo_created(db, t)
    return t


async def add_todos_bulk(
    db: AsyncSession,
    items: list[dict],
    *,
    batch_size: int = 1000,
) -> int:
    """批量写入待办（调用方已做好去重）：
    - 当推送策略判定无需即时取 Todo.id（如默认汇总/关闭模式下的对账待办或 ERP 异常待办）时，
      直接按批 multi-row INSERT，避免数万次逐条 flush 与 N+1 策略查询；
    - 需要即时推送或原生待办弹窗时自动回退为批量 ORM flush + 批量钩子，保持行为 100% 一致。"""
    if not items:
        return 0
    now = clock.now()
    rows: list[dict] = []
    for item in items:
        due_at = item.get("due_at")
        due_hours = item.get("due_hours")
        if due_at is None and due_hours is not None:
            due_at = now + timedelta(hours=due_hours)
        rows.append({
            "user_id": int(item["user_id"]),
            "kind": item["kind"],
            "title": item["title"],
            "ref_type": item.get("ref_type"),
            "ref_id": item.get("ref_id"),
            "level": int(item.get("level", 1)),
            "is_notice": bool(item.get("notice", False)),
            "due_at": due_at,
            "state": "OPEN",
            "parent_id": item.get("parent_id"),
            "escalated": 0,
            "push_state": None,
            "push_tries": 0,
            "wecom_todo_id": None,
            "wecom_todo_state": None,
            "wecom_todo_tries": 0,
            "created_at": item.get("created_at") or now,
            "done_at": None,
        })

    step = max(1, int(batch_size or 1000))
    needs_post = await prepare_todos_bulk(db, rows)
    if not needs_post:
        for i in range(0, len(rows), step):
            await db.execute(insert(Todo), rows[i:i + step])
        return len(rows)

    for i in range(0, len(rows), step):
        objs = [Todo(**r) for r in rows[i:i + step]]
        db.add_all(objs)
        await db.flush()
        await emit_todos_created(db, objs)
    return len(rows)


async def notify(db: AsyncSession, user_id: int, title: str, ref_type: str | None = None, ref_id: int | None = None) -> None:
    await add_todo(db, user_id, "NOTICE", title, ref_type, ref_id, notice=True)


async def close_todos(
    db: AsyncSession,
    ref_type: str,
    ref_id: int,
    kinds: tuple[str, ...] | None = None,
    *,
    exclude_user_id: int | None = None,
) -> None:
    cond = [Todo.ref_type == ref_type, Todo.ref_id == ref_id, Todo.state == "OPEN"]
    if kinds:
        cond.append(Todo.kind.in_(kinds))
    if exclude_user_id is not None:
        cond.append(Todo.user_id != exclude_user_id)
    ids = list((await db.scalars(select(Todo.id).where(*cond))).all())
    if not ids:
        return
    await db.execute(update(Todo).where(Todo.id.in_(ids)).values(state="DONE", done_at=clock.now()))
    await emit_todos_closed(db, ids)


_TODO_SCAN_SIZE = 10000
_LEGACY_SYNC_PREFIX = {"wecom_sync": "企业微信通讯录同步失败：", "material_sync": "金蝶物料同步失败："}


def _legacy_sync_alerts(prefix: str):
    """旧版两类失败共用 job/0。只按明确的一级标题、二级父记录和三级标题识别来源。"""
    legacy = and_(Todo.ref_type == "job", Todo.ref_id == 0)
    primary = and_(Todo.kind == "SYNC_FAIL", Todo.level == 1, Todo.title.startswith(prefix))
    parents = select(Todo.id).where(legacy, primary).correlate(None)
    return and_(legacy, or_(
        primary,
        and_(Todo.kind == "SYNC_FAIL", Todo.level == 2, Todo.parent_id.in_(parents)),
        and_(Todo.kind == "NOTICE", Todo.title.startswith("【三级挂账】" + prefix)),
    ))


async def close_todos_bulk(
    db: AsyncSession, ref_type: str, ref_ids: list[int], kinds: tuple[str, ...] | None = None,
    *, include_legacy_sync: bool = True,
) -> None:
    """批量办结移出范围的待办，取消未发推送，保留办结记录和企微原生待办销项。"""
    now = clock.now()
    ids = list(dict.fromkeys(ref_ids))
    # todo 没有 ref_id 索引。按主键递增分页取 ID，避免每写 500 条都从头扫描历史通知。
    for start in range(0, len(ids), _TODO_SCAN_SIZE):
        group = ids[start:start + _TODO_SCAN_SIZE]
        scope = and_(Todo.ref_type == ref_type, Todo.ref_id.in_(group))
        if kinds is not None:
            match = Todo.kind.in_(kinds)
            # 二级沿用原 kind，三级转为 NOTICE。同一单据上的普通通知仍需供本人阅读。
            sync_failure = ref_type in _LEGACY_SYNC_PREFIX and "SYNC_FAIL" in kinds
            if (ref_type == "docrecon" and "RECON_CONFIRM" in kinds) or (
                ref_type == "erpline" and "ERP_UNBOUND" in kinds
            ) or sync_failure:
                match = or_(match, and_(Todo.kind == "NOTICE", Todo.title.startswith("【三级挂账】")))
            scope = and_(scope, match)
            if sync_failure and include_legacy_sync and 0 in group:
                scope = or_(scope, _legacy_sync_alerts(_LEGACY_SYNC_PREFIX[ref_type]))
        stmt = select(Todo.id).where(scope, Todo.state == "OPEN")
        last_id = 0
        while True:
            page = stmt.where(Todo.id > last_id).order_by(Todo.id).limit(_TODO_SCAN_SIZE)
            todo_ids = list(await db.scalars(page))
            for offset in range(0, len(todo_ids), 500):
                batch = todo_ids[offset:offset + 500]
                await db.execute(
                    update(Todo).where(Todo.id.in_(batch), Todo.state == "OPEN").values(
                        state="DONE", done_at=now,
                        push_state=case((Todo.push_state.in_(("PENDING", "WAIT")), None), else_=Todo.push_state),
                    )
                )
                await emit_todos_closed(db, batch)
            if len(todo_ids) < _TODO_SCAN_SIZE:
                break
            last_id = todo_ids[-1]


async def close_todo_ids(db: AsyncSession, ids: list[int]) -> None:
    """交接只销项失效责任人的任务及其二、三级派生记录，保留其他人的任务。"""
    todo_ids = list(set(ids))
    now = clock.now()
    for start in range(0, len(todo_ids), 400):
        group = todo_ids[start:start + 400]
        affected = list(await db.scalars(select(Todo.id).where(
            Todo.state == "OPEN", or_(Todo.id.in_(group), Todo.parent_id.in_(group)),
        )))
        for offset in range(0, len(affected), 500):
            batch = affected[offset:offset + 500]
            await db.execute(update(Todo).where(Todo.id.in_(batch), Todo.state == "OPEN").values(
                state="DONE", done_at=now,
                push_state=case((Todo.push_state.in_(("PENDING", "WAIT")), None), else_=Todo.push_state),
            ))
            await emit_todos_closed(db, batch)


async def close_todo(db: AsyncSession, t: Todo, done_at: datetime | None = None) -> None:
    if t.state != "OPEN":
        return
    t.state, t.done_at = "DONE", done_at or clock.now()
    await db.flush()
    await emit_todos_closed(db, [t.id])


async def purge_todos(db: AsyncSession, ref_type: str, ref_id: int) -> None:
    """删除关联对象（如已删申请或已撤绑未签收行）的待办；等待向企微销项的仅解除关联引用。"""
    for t in list((await db.scalars(select(Todo).where(Todo.ref_type == ref_type, Todo.ref_id == ref_id))).all()):
        if t.wecom_todo_id and t.wecom_todo_state == "CLOSING":
            t.ref_type = None
            t.ref_id = None
        else:
            await db.delete(t)


async def delete_todos(db: AsyncSession, todos: list[Todo]) -> int:
    """系统管理员物理删除待办记录；删除前触发钩子处理企微原生待办销项并解除子待办 parent_id 引用。"""
    rows = [t for t in todos if t is not None]
    if not rows:
        return 0
    await emit_todos_deleted(db, rows)
    ids = [t.id for t in rows]
    await db.execute(update(Todo).where(Todo.parent_id.in_(ids)).values(parent_id=None))
    await db.execute(delete(Todo).where(Todo.id.in_(ids)))
    await db.flush()
    return len(ids)


async def delete_todo(db: AsyncSession, t: Todo) -> None:
    await delete_todos(db, [t])


async def delete_user_todos(db: AsyncSession, uid: int) -> None:
    """删除尚未产生业务记录的账号名下全部待办与通知。"""
    await db.execute(delete(Todo).where(or_(Todo.user_id == uid, and_(Todo.ref_type == "user", Todo.ref_id == uid))))


PENDING_KEY = "wecom_offboard_pending"


async def pending_bindings(db: AsyncSession) -> tuple[dict[int, str], bool]:
    """只针对同一企微身份限制清零。旧库首次同步前兼容未结离职待办。"""
    raw = await kv_get(db, PENDING_KEY)
    if raw is not None:
        return {int(k): v for k, v in raw.items()}, False
    ids = select(Todo.ref_id).where(Todo.kind == "OFFBOARD", Todo.ref_type == "user", Todo.state == "OPEN")
    rows = await db.execute(select(User.id, User.wecom_userid).where(
        User.id.in_(ids), User.active.is_(True), User.wecom_userid.is_not(None),
    ))
    return dict(rows.all()), True


async def users_with_role(db: AsyncSession, role: str) -> list[User]:
    pending, _ = await pending_bindings(db)
    rows = await db.scalars(select(User).where(
        User.active.is_(True), User.roles.like(f"%{role}%")
    ).order_by(User.id))
    return [u for u in rows if role in u.role_set and not (
        u.wecom_userid and pending.get(u.id) == u.wecom_userid)]

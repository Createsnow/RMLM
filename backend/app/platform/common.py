"""平台公共工具：精度转换、单据序列、字典查询、SysSetting 键值读写、任务状态与待办通知。"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import json

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session

from ..core import clock
from ..db.models import DictItem, Sequence, SysSetting, Todo, User
from .hooks import emit_todo_created, emit_todos_closed


def D(v) -> Decimal:
    """统一数量精度（3 位小数）。"""
    return Decimal(str(v or 0)).quantize(Decimal("0.001"))


def qs(v) -> str:
    """数量转文本：去掉多余的 0（20.000 → 20，13.500 → 13.5）。"""
    t = format(D(v).normalize(), "f")
    return "0" if t in ("-0", "") else t


def next_seq(db: Session, name: str) -> int:
    row = db.execute(select(Sequence).where(Sequence.name == name).with_for_update()).scalar_one_or_none()
    if row is None:
        row = Sequence(name=name, value=0)
        db.add(row)
        db.flush()
    row.value += 1
    db.flush()
    return row.value


def new_code(db: Session) -> str:
    """本系统发的临时物料码（未配置仓储接口时使用）。"""
    return f"RM{next_seq(db, 'code'):08d}"


def new_line_no(db: Session) -> str:
    """签收前的领用行内部编号（已接仓储时用；签收扫码后换成仓储条码）。"""
    return f"LN{next_seq(db, 'line'):08d}"


def new_no(db: Session, prefix: str) -> str:
    day = clock.today().strftime("%Y%m%d")
    return f"{prefix}-{day}-{next_seq(db, prefix + day):04d}"


def period_of(d: date | datetime) -> str:
    return d.strftime("%Y-%m")


def quarter_of(d: date | datetime) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    import calendar

    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def dict_codes(db: Session, dict_type: str, active_only: bool = True) -> dict[str, str]:
    q = select(DictItem).where(DictItem.dict_type == dict_type)
    if active_only:
        q = q.where(DictItem.active.is_(True))
    return {d.code: d.name for d in db.scalars(q)}


# ------------------------------------------------------------------ 统一键值与定时任务状态（sys_setting）
JOB_PREFIX = "job:"


def kv_get(db: Session, key: str, default=None):
    """读取 sys_setting 中以 JSON 存储的值；不存在或解析失败返回 default。"""
    row = db.get(SysSetting, key)
    if row is None or not row.value:
        return default
    try:
        return json.loads(row.value)
    except ValueError:
        return default


def kv_set(db: Session, key: str, value, *, updated_by: int | None = None) -> SysSetting:
    """将 JSON 可序列化值写入 sys_setting（有则更新，无则新建）。"""
    return setting_set(db, key, json.dumps(value, ensure_ascii=False), updated_by=updated_by)


def setting_set(db: Session, key: str, raw_value: str, *, updated_by: int | None = None) -> SysSetting:
    """将原始字符串值写入 sys_setting（统一收口 sys_setting 写入入口）。"""
    now = clock.now()
    row = db.get(SysSetting, key)
    if row is None:
        row = SysSetting(key=key, value=raw_value, updated_by=updated_by, updated_at=now)
        db.add(row)
    else:
        row.value = raw_value
        row.updated_by = updated_by
        row.updated_at = now
    db.flush()
    return row


def kv_list(db: Session, prefix: str) -> dict[str, object]:
    """按前缀读取 sys_setting 中的 JSON 值，返回 {去掉前缀后的子键: 反序列化值}。"""
    out: dict[str, object] = {}
    for row in db.scalars(select(SysSetting).where(SysSetting.key.like(f"{prefix}%")).order_by(SysSetting.key)):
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


def get_job(db: Session, name: str) -> JobState | None:
    data = kv_get(db, f"{JOB_PREFIX}{name}")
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


def put_job(db: Session, jr: JobState) -> JobState:
    kv_set(
        db,
        f"{JOB_PREFIX}{jr.name}",
        {
            "last_run_at": jr.last_run_at.isoformat() if jr.last_run_at else None,
            "last_key": jr.last_key,
            "last_result": jr.last_result,
        },
    )
    return jr


def save_job(
    db: Session,
    name: str,
    *,
    last_run_at: datetime | None = None,
    last_key: str | None = None,
    last_result: str | None = None,
) -> JobState:
    cur = get_job(db, name) or JobState(name=name)
    if last_run_at is not None:
        cur.last_run_at = last_run_at
    if last_key is not None:
        cur.last_key = last_key
    if last_result is not None:
        cur.last_result = last_result
    return put_job(db, cur)


# ------------------------------------------------------------------ 待办与通知
def add_todo(
    db: Session,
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
) -> Todo | None:
    if dedupe:
        exists = db.scalar(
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
    )
    db.add(t)
    db.flush()
    emit_todo_created(db, t)
    return t


def notify(db: Session, user_id: int, title: str, ref_type: str | None = None, ref_id: int | None = None) -> None:
    add_todo(db, user_id, "NOTICE", title, ref_type, ref_id, notice=True)


def close_todos(db: Session, ref_type: str, ref_id: int, kinds: tuple[str, ...] | None = None) -> None:
    cond = [Todo.ref_type == ref_type, Todo.ref_id == ref_id, Todo.state == "OPEN"]
    if kinds:
        cond.append(Todo.kind.in_(kinds))
    ids = list(db.scalars(select(Todo.id).where(*cond)))
    if not ids:
        return
    db.execute(update(Todo).where(Todo.id.in_(ids)).values(state="DONE", done_at=clock.now()))
    emit_todos_closed(db, ids)


def close_todo(db: Session, t: Todo, done_at: datetime | None = None) -> None:
    if t.state != "OPEN":
        return
    t.state, t.done_at = "DONE", done_at or clock.now()
    db.flush()
    emit_todos_closed(db, [t.id])


def purge_todos(db: Session, ref_type: str, ref_id: int) -> None:
    """删除关联对象（如已删申请或已撤绑未签收行）的待办；等待向企微销项的仅解除关联引用。"""
    for t in list(db.scalars(select(Todo).where(Todo.ref_type == ref_type, Todo.ref_id == ref_id))):
        if t.wecom_todo_id and t.wecom_todo_state == "CLOSING":
            t.ref_type = None
            t.ref_id = None
        else:
            db.delete(t)


def delete_user_todos(db: Session, uid: int) -> None:
    """删除尚未产生业务记录的账号名下全部待办与通知。"""
    db.execute(delete(Todo).where(or_(Todo.user_id == uid, and_(Todo.ref_type == "user", Todo.ref_id == uid))))


def users_with_role(db: Session, role: str) -> list[User]:
    return [u for u in db.scalars(select(User).where(User.active.is_(True), User.roles.like(f"%{role}%")))
            if role in u.role_set]

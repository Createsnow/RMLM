"""看板、统计报表、历史基线与双轨抽查路由。"""
import io

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ...api.deps import current_user, get_db
from ...core import clock
from ...db.models import User
from ...platform.policies import require_perm
from .services import history, parallel, reports

router = APIRouter(prefix="/api")


@router.get("/reports/dashboard")
async def dashboard(period: str = "year", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await reports.dashboard(db, user, period=period)


@router.get("/reports/weekly")
async def weekly(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await reports.weekly_hanging(db, user)


@router.get("/reports/projects")
async def project_view(project_id: int | None = None, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await reports.project_view(db, user, project_id)


@router.get("/reports/loss")
async def loss(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await reports.loss_report(db, user)


@router.get("/reports/monthly")
async def monthly(period: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "report:monthly")
    return await reports.monthly_lists(db, period)


@router.get("/reports/quarterly")
async def quarterly(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await reports.quarterly_lists(db, user)


@router.get("/history")
async def history_list(
    q: str = "",
    project: str = "",
    dest: str = "",
    batch: str = "",
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    require_perm(user, "history:view")
    return await history.query(db, q, project, dest, batch)


@router.get("/history/rules")
async def history_rules(user: User = Depends(current_user)):
    return {"rules": history.rules(), "columns": history.COLUMNS, "virtual_project": history.VIRTUAL_PROJECT}


@router.post("/history/import")
async def history_import(file: UploadFile = File(...), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    raw = await file.read()
    return await history.import_xlsx(db, user, io.BytesIO(raw))


@router.get("/history/check")
async def history_check(batch: str = "", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "history:view")
    return await history.check(db, batch)


@router.get("/parallel")
async def parallel_list(week: str = "", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_perm(user, "parallel:view")
    week = week or parallel.week_of(clock.today())
    rows = await parallel.list_week(db, week)
    return {"week": week, "rows": await parallel.rows_out(db, rows), "summary": await parallel.summary(db)}


@router.post("/parallel/sample")
async def parallel_sample(week: str = "", user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    week = week or parallel.week_of(clock.today())
    rows = await parallel.sample(db, user, week)
    return {"week": week, "rows": await parallel.rows_out(db, rows), "summary": await parallel.summary(db)}


class ParallelIn(BaseModel):
    result: str
    note: str | None = None


@router.post("/parallel/{pid}")
async def parallel_mark(pid: int, body: ParallelIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    pc = await parallel.mark(db, user, pid, body.result, body.note)
    return (await parallel.rows_out(db, [pc]))[0]

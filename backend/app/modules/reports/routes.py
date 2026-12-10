"""看板、统计报表、历史基线与双轨抽查路由。"""
from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ...api.deps import current_user, get_db
from ...core import clock
from ...db.models import User
from ...platform.policies import require_perm
from .services import history, parallel, reports

router = APIRouter(prefix="/api")


@router.get("/reports/dashboard")
def dashboard(period: str = "year", user: User = Depends(current_user), db: Session = Depends(get_db)):
    return reports.dashboard(db, user, period=period)


@router.get("/reports/weekly")
def weekly(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return reports.weekly_hanging(db, user)


@router.get("/reports/projects")
def project_view(project_id: int | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return reports.project_view(db, user, project_id)


@router.get("/reports/loss")
def loss(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return reports.loss_report(db, user)


@router.get("/reports/monthly")
def monthly(period: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "report:monthly")
    return reports.monthly_lists(db, period)


@router.get("/reports/quarterly")
def quarterly(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return reports.quarterly_lists(db, user)


@router.get("/history")
def history_list(
    q: str = "",
    project: str = "",
    dest: str = "",
    batch: str = "",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_perm(user, "history:view")
    return history.query(db, q, project, dest, batch)


@router.get("/history/rules")
def history_rules(user: User = Depends(current_user)):
    return {"rules": history.rules(), "columns": history.COLUMNS, "virtual_project": history.VIRTUAL_PROJECT}


@router.post("/history/import")
def history_import(file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    return history.import_xlsx(db, user, file.file)


@router.get("/history/check")
def history_check(batch: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "history:view")
    return history.check(db, batch)


@router.get("/parallel")
def parallel_list(week: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_perm(user, "parallel:view")
    week = week or parallel.week_of(clock.today())
    rows = parallel.list_week(db, week)
    return {"week": week, "rows": parallel.rows_out(db, rows), "summary": parallel.summary(db)}


@router.post("/parallel/sample")
def parallel_sample(week: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    week = week or parallel.week_of(clock.today())
    rows = parallel.sample(db, user, week)
    return {"week": week, "rows": parallel.rows_out(db, rows), "summary": parallel.summary(db)}


class ParallelIn(BaseModel):
    result: str
    note: str | None = None


@router.post("/parallel/{pid}")
def parallel_mark(pid: int, body: ParallelIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pc = parallel.mark(db, user, pid, body.result, body.note)
    return parallel.rows_out(db, [pc])[0]

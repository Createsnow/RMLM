"""基础资料 Excel 批量导入（项目、物料）。"""
import asyncio
import io

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....db.models import Material, Project, User
from ....platform.policies import require_perm


def _read_master_rows(raw: bytes, kind: str) -> tuple[int, list[tuple]]:
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        header = next(rows_iter, None) or ()
        closed_col = 2
        if kind == "project":
            for idx, cell in enumerate(header):
                h = str(cell or "").strip()
                if idx >= 2 and ("结项" in h or "closed" in h.lower()):
                    closed_col = idx
                    break
        rows = [r for r in rows_iter if r and r[0]]
        return closed_col, rows
    finally:
        wb.close()


async def import_master_xlsx(db: AsyncSession, op: User, kind: str, fileobj) -> int:
    """项目：编码|名称|已结项(是/否)；物料：编码|名称|规格|单位|单价|类别"""
    require_perm(op, "master:edit")
    raw = fileobj if isinstance(fileobj, (bytes, bytearray)) else fileobj.read()
    closed_col, rows = await asyncio.to_thread(_read_master_rows, bytes(raw), kind)
    n = 0
    for row in rows:
        code = str(row[0]).strip()
        if kind == "project":
            p = await db.scalar(select(Project).where(Project.code == code)) or Project(code=code)
            p.name = str((row[1] if len(row) > 1 else None) or code)
            closed_val = row[closed_col] if len(row) > closed_col else None
            p.closed = str(closed_val or "").strip() in ("是", "1", "Y", "y", "True", "true")
            db.add(p)
        else:
            m = await db.scalar(select(Material).where(Material.code == code)) or Material(code=code)
            m.name, m.spec, m.unit = str(row[1]), (str(row[2]) if row[2] else None), str(row[3] or "个")
            m.unit_price = row[4] if row[4] not in (None, "") else m.unit_price
            m.category = str(row[5]) if len(row) > 5 and row[5] else None
            db.add(m)
        n += 1
    await db.flush()
    return n

"""演示数据（全部为虚构人员与数据），用于试用和培训。

用法：
    cd backend && python -m scripts.demo_seed          # 往当前 RMLM_DATABASE_URL 写入演示数据
所有演示账号密码均为 Demo@1234。
"""
import asyncio
from datetime import timedelta

from sqlalchemy import select

from app.core import clock
from app.db import SessionLocal
from app.main import init_db
from app.db.models import Location, Material, Project, User
from app.core.security import hash_password_async
from app.modules.erp.services import erp
from app.modules.ledger.services import lineops
from app.modules.requisition.services import requisition
from app.platform.photos import save_photo

PW = "Demo@1234"


async def _seed() -> None:
    await init_db()
    async with SessionLocal() as db:
        if await db.scalar(select(User.id).where(User.username == "demo_vp")):
            print("演示数据已存在，跳过")
            return

        async def mk(username, name, title, roles="USER", manager=None):
            u = User(username=username, name=name, title=title, roles=roles, password_hash=await hash_password_async(PW),
                     manager_id=manager.id if manager else None)
            db.add(u)
            await db.flush()
            return u

        vp = await mk("demo_vp", "演示-审核负责人", "研发副总", "USER,APPROVER")
        head = await mk("demo_head", "演示-经理", "工程高级经理", "USER,APPROVER", vp)
        lead = await mk("demo_lead", "演示-组长", "工艺开发工程师", "USER", head)
        lab = await mk("demo_lab", "演示-实验室组长", "可靠性工程师", "USER", head)
        eng1 = await mk("demo_eng1", "演示-工程师甲", "助理工艺工程师", "USER", lead)
        eng2 = await mk("demo_eng2", "演示-工程师乙", "助理工艺工程师", "USER", lead)
        tester = await mk("demo_lab1", "演示-测试员", "实验室测试员", "USER", lab)
        keeper = await mk("demo_keeper", "演示-领料对账员甲", "助理工艺工程师", "USER,KEEPER", head)
        await mk("demo_keeper2", "演示-领料对账员乙", "工艺计划员", "USER,KEEPER", head)
        await mk("demo_fin", "演示-关账复核员", "成本会计", "USER,FINANCE")
        await mk("demo_admin", "演示-系统管理员", "系统管理员", "USER,ADMIN")
        await mk("demo_approver", "演示-审核人", "项目管理工程师", "USER,APPROVER", head)

        db.add_all([
            Project(code="PDJ20251101", name="1195 客户 3456F 返修方案验证"),
            Project(code="RD202519", name="实验室测试线 MPO/APC"),
            Project(code="PRC20251209", name="B 栋 4F shuffle 开新线"),
            Project(code="试制-1300", name="1300 项目试制（ERP 虚拟项目）"),
            Material(code="1231346", name="MPO 散件+插芯", spec="MPO 3.0 SM 公头 黄色外框", unit="套", unit_price=38.5),
            Material(code="1220987", name="空管", spec="SX 2.2 PVC 内 1.5 hytrel", unit="米", unit_price=1.2),
            Material(code="1000454", name="室内光缆", spec="SM G657A1 带纤 12 芯", unit="米", unit_price=4.8),
            Material(code="F9132074", name="光纤跳线", spec="1xMPO(F)/APC-16xLC", unit="条", unit_price=126),
            Location(code="A3-TC3", name="A 栋 3 楼工具柜 3", kind="STOCK"),
            Location(code="B3-ANA", name="B 栋 3 楼工程分析室", kind="STOCK"),
            Location(code="B2-LAB", name="B 栋 2 楼可靠性实验室", kind="STOCK"),
            Location(code="B4-WS3", name="B 栋 4F shuffle 产线 3 号工位", kind="STATION"),
            Location(code="BOX-1", name="研发报废暂存区 箱 1", kind="SCRAP_BOX"),
            Location(code="BOX-2", name="研发报废暂存区 箱 2", kind="SCRAP_BOX"),
        ])
        await db.flush()
        proj = {p.code: p for p in (await db.scalars(select(Project))).all()}
        mat = {m.code: m for m in (await db.scalars(select(Material))).all()}

        async def photo(u):
            return [(await save_photo(db, u, _img())).id]

        async def flow(user, approver, pcode, mcode, qty, sign=True, approve=True, **kw):
            req = await requisition.create(db, user, {
                "project_id": proj[pcode].id, "reason_code": kw.pop("reason", "R01"), "remark": kw.pop("remark", "演示：验证明细"),
                "expected_return": (clock.today() + timedelta(days=kw.pop("days", 30))).isoformat(),
                "items": [{"material_id": mat[mcode].id, "qty": qty}], **kw})
            if not approve:
                return req, None
            await requisition.decide(db, approver, req, True, None)
            await requisition.claim_issue(db, keeper, req)
            doc = await erp.save_doc(db, keeper, {"no": f"QTCK-DEMO-{req.id:04d}", "doc_type": "LL",
                                                  "remark": req.no, "lines": [{"material_code": mcode, "qty": qty}]})
            line = await erp.bind(db, keeper, req.items[0].id, doc.lines[0].id, expected_qty=doc.lines[0].qty)
            if sign:
                await lineops.sign(db, line, user, await photo(user))  # 演示环境不接仓储，使用 RM 临时码
            return req, line

        _, l1 = await flow(eng1, lead, "PDJ20251101", "1220987", 20, customer_code="1195")
        await lineops.consume(db, l1, eng1, 5, "D02", False, None, "3456F 返修验证", await photo(eng1))
        await lineops.consume(db, l1, eng1, 1.5, None, True, "L1", "裁剪损耗", await photo(eng1))
        _, l2 = await flow(eng1, lead, "PDJ20251101", "1231346", 6, customer_code="1195")
        await lineops.transfer_request(db, l2, eng1, tester.id, "交实验室做可靠性测试")
        _, l3 = await flow(eng2, lead, "RD202519", "1000454", 45, days=1, customer_code="0832")
        await lineops.consume(db, l3, eng2, 20, "D01", False, None, "12PCS 测试线制作完成", await photo(eng2), ship_no="XSCK-2601-0032")
        await flow(eng2, lead, "PRC20251209", "F9132074", 2, sign=False)
        await flow(eng1, lead, "RD202519", "1000454", 10, approve=False, customer_code="0832", remark="待审核的演示申请")
        await flow(tester, lab, "试制-1300", "1231346", 4, long_cycle=True, long_cycle_months=6, days=150, reason="R03",
                   customer_code="1300", remark="长周期可靠性老化测试")
        await db.commit()
        print("演示数据已写入。演示账号（密码 Demo@1234）：")
        for u in (await db.scalars(select(User).where(User.username.like("demo_%")))).all():
            print(f"  {u.username:12s} {u.name}  {u.roles}")


def main() -> None:
    asyncio.run(_seed())


def _img() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (120, 140, 90)).save(buf, "JPEG")
    return buf.getvalue()


if __name__ == "__main__":
    main()

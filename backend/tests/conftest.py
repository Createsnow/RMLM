"""测试使用独立的 MySQL 库（默认 rmlm_test），每个用例前清空数据。

组织（全部为虚构人员）：
    顶层管理员 vp
    └─ 部门经理 head
       ├─ 组长 lead_a ── 组员 a1, a2
       ├─ 组长 lead_b ── 组员 b1
       └─ 领料专员 keeper
    关账复核员 fin、系统管理员 admin、admin2
"""
import asyncio
import io
import os
import tempfile
from datetime import datetime

os.environ.setdefault("RMLM_DATABASE_URL",
                      "mysql+asyncmy://rmlm:rmlm_dev@127.0.0.1:3306/rmlm_test?charset=utf8mb4")
os.environ.setdefault("RMLM_DB_NULL_POOL", "1")
os.environ["RMLM_SCHEDULER"] = "0"
os.environ.setdefault("RMLM_STATIC_DIR", "__test_no_static__")
os.environ.setdefault("RMLM_JWT_SECRET", "test-only-secret-0123456789abcdef")
os.environ["RMLM_PHOTO_DIR"] = tempfile.mkdtemp(prefix="rmlm-photos-")

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.core import clock
from app import db as dbmod
from app.main import app, init_db
from app.db.models import Location, Material, Project, User
from app.core.security import hash_password

PW = "Passw0rd!"
_PW_HASH = hash_password(PW)


@pytest.fixture(scope="session", autouse=True)
def _schema():
    from sqlalchemy import inspect

    async def _setup() -> None:
        def _drop_all(sync_conn) -> None:
            insp = inspect(sync_conn)
            for vname in insp.get_view_names():
                sync_conn.execute(text(f"DROP VIEW IF EXISTS `{vname}`"))
            for name in insp.get_table_names():
                if not name.startswith("sqlite_"):
                    sync_conn.execute(text(f"DROP TABLE IF EXISTS `{name}`"))

        async with dbmod.engine.begin() as conn:
            await conn.run_sync(_drop_all)
        await init_db()

    asyncio.run(_setup())
    yield


@pytest.fixture(autouse=True)
def _clean():
    async def _clear() -> None:
        async with dbmod.engine.begin() as conn:
            if dbmod.engine.dialect.name == "mysql":
                for t in reversed(dbmod.Base.metadata.sorted_tables):
                    if t.name != "dict_item":
                        await conn.execute(text(f"DELETE FROM `{t.name}`"))
            else:
                for t in reversed(dbmod.Base.metadata.sorted_tables):
                    if t.name != "dict_item":
                        await conn.execute(t.delete())

    asyncio.run(_clear())
    clock.set_now(datetime(2026, 11, 2, 9, 0, 0))
    yield
    clock.set_now(None)


class Api:
    def __init__(self, client: TestClient):
        self.c = client
        self.tokens: dict[str, str] = {}

    def login(self, username: str) -> str:
        if username not in self.tokens:
            r = self.c.post("/api/auth/login", json={"username": username, "password": PW})
            assert r.status_code == 200, r.text
            self.tokens[username] = r.json()["token"]
        return self.tokens[username]

    def _h(self, who):
        return {"Authorization": f"Bearer {self.login(who)}"}

    def get(self, who, url, **kw):
        return self.c.get(url, headers=self._h(who), **kw)

    def post(self, who, url, json=None, **kw):
        return self.c.post(url, headers=self._h(who), json=json, **kw)

    def put(self, who, url, json=None, **kw):
        return self.c.put(url, headers=self._h(who), json=json, **kw)

    def ok(self, resp):
        assert resp.status_code == 200, resp.text
        return resp.json()

    def photo(self, who) -> int:
        buf = io.BytesIO()
        Image.new("RGB", (64, 48), (200, 80, 80)).save(buf, "PNG")
        r = self.c.post("/api/photos", headers=self._h(who), files={"file": ("p.png", buf.getvalue(), "image/png")})
        return self.ok(r)["id"]


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield Api(client)


@pytest.fixture
def org(api):
    async def _seed() -> None:
        async with dbmod.SessionLocal() as db:
            await db.execute(text("DELETE FROM users"))

            async def mk(username, name, roles="USER", manager=None):
                u = User(username=username, name=name, roles=roles, password_hash=_PW_HASH,
                         manager_id=manager.id if manager else None)
                db.add(u)
                await db.flush()
                return u

            vp = await mk("vp", "副总", "USER,MANAGER")
            head = await mk("head", "负责人", "USER,MANAGER", vp)
            lead_a = await mk("lead_a", "组长甲", "USER", head)
            lead_b = await mk("lead_b", "组长乙", "USER", head)
            a1 = await mk("a1", "组员甲一", "USER", lead_a)
            a2 = await mk("a2", "组员甲二", "USER", lead_a)
            b1 = await mk("b1", "组员乙一", "USER", lead_b)
            keeper = await mk("keeper", "领料员", "USER,KEEPER,RECON", head)
            await mk("fin", "关账复核员", "USER,FINANCE")
            await mk("admin", "管理员", "USER,ADMIN")
            await mk("admin2", "管理员二", "USER,ADMIN")
            db.add_all([
                Project(code="PDJ001", name="测试项目一"),
                Project(code="PDJ999", name="已结项项目", closed=True),
                Material(code="M-CABLE", name="室内光缆", spec="12芯", unit="米", unit_price=2.5),
                Material(code="M-MPO", name="MPO 散件", spec="母头", unit="套", unit_price=30),
                Location(code="LOC-A3", name="A栋3楼工具柜3", kind="STOCK"),
                Location(code="LOC-B4", name="B栋4F产线3号工位", kind="STATION"),
                Location(code="BOX-1", name="报废箱1", kind="SCRAP_BOX"),
            ])
            await db.commit()

    asyncio.run(_seed())
    return api


def ids(db_model, **filters):
    async def _q():
        async with dbmod.SessionLocal() as db:
            from sqlalchemy import select

            q = select(db_model)
            for k, v in filters.items():
                q = q.where(getattr(db_model, k) == v)
            return await db.scalar(q)

    return asyncio.run(_q())


@pytest.fixture
def ref():
    """按编码 / 账号取 id 的小工具。"""
    class R:
        def user(self, username):
            return ids(User, username=username).id

        def project(self, code):
            return ids(Project, code=code).id

        def material(self, code):
            return ids(Material, code=code).id

        def location(self, code):
            return ids(Location, code=code).id

    return R()

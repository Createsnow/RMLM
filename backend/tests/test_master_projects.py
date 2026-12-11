"""基础资料项目新建校验、单个删除与批量删除测试。"""
import asyncio

from app import db as dbmod
from app.db.models import Project

from .helpers import issue, make_req


def _proj_exists(pid: int) -> bool:
    async def _q():
        async with dbmod.SessionLocal() as db:
            return await db.get(Project, pid) is not None

    return asyncio.run(_q())


def test_project_create_validation_and_delete_permissions(org):
    # 1. 新建/保存基础校验
    assert org.post("keeper", "/api/projects", {"code": "   ", "name": "空编码"}).status_code == 400
    assert org.post("keeper", "/api/projects", {"code": "P-EMPTY", "name": "   "}).status_code == 400
    assert org.post("keeper", "/api/projects", {"code": "C" * 65, "name": "过长编码"}).status_code == 400
    assert org.post("keeper", "/api/projects", {"code": "P-LONG", "name": "名" * 256}).status_code == 400

    # 自动去除首尾空白
    p1 = org.ok(org.post("keeper", "/api/projects", {"code": "  PDJ-DEL-1  ", "name": "  待删项目一  "}))
    p2 = org.ok(org.post("admin", "/api/projects", {"code": "PDJ-DEL-2", "name": "待删项目二"}))
    rows = {p["id"]: p for p in org.ok(org.get("keeper", "/api/projects?include_closed=true"))}
    assert rows[p1["id"]]["code"] == "PDJ-DEL-1" and rows[p1["id"]]["name"] == "待删项目一"

    # 2. 无 master:edit 权限的用户不可单个或批量删除项目
    for who in ("a1", "lead_a", "fin", "vp"):
        assert org.c.delete(f"/api/projects/{p1['id']}", headers=org._h(who)).status_code == 403
        assert org.post(who, "/api/projects/batch-delete", {"ids": [p1["id"]]}).status_code == 403

    # 3. 领料专员与系统管理员可删除无业务记录的新建项目
    assert org.ok(org.c.delete(f"/api/projects/{p1['id']}", headers=org._h("keeper"))) == {"ok": True}
    assert org.ok(org.c.delete(f"/api/projects/{p2['id']}", headers=org._h("admin"))) == {"ok": True}
    assert not _proj_exists(p1["id"])
    assert not _proj_exists(p2["id"])
    remaining_ids = {p["id"] for p in org.ok(org.get("keeper", "/api/projects?include_closed=true"))}
    assert p1["id"] not in remaining_ids and p2["id"] not in remaining_ids

    # 4. 重复删除或不存在项目返回 404
    assert org.c.delete(f"/api/projects/{p1['id']}", headers=org._h("keeper")).status_code == 404
    assert org.c.delete("/api/projects/999999", headers=org._h("admin")).status_code == 404


def test_project_delete_blocked_by_business_refs(org, ref):
    # 1. 已被领料申请引用的项目不可删除；撤回后仍被申请记录引用，同样不可删除；删除未开单申请后方可删除
    p_req = org.ok(org.post("keeper", "/api/projects", {"code": "PDJ-REF-REQ", "name": "含申请项目"}))
    req = make_req(org, ref, who="a1", project_id=p_req["id"])

    r_pending = org.c.delete(f"/api/projects/{p_req['id']}", headers=org._h("keeper"))
    assert r_pending.status_code == 400
    assert "业务记录" in r_pending.json()["detail"]
    assert "领料申请" in r_pending.json()["detail"]
    assert "已结项" in r_pending.json()["detail"]

    org.ok(org.post("a1", f"/api/requisitions/{req['id']}/cancel"))
    r_cancelled = org.c.delete(f"/api/projects/{p_req['id']}", headers=org._h("admin"))
    assert r_cancelled.status_code == 400 and "领料申请" in r_cancelled.json()["detail"]

    org.ok(org.c.delete(f"/api/requisitions/{req['id']}", headers=org._h("a1")))
    assert org.ok(org.c.delete(f"/api/projects/{p_req['id']}", headers=org._h("keeper"))) == {"ok": True}

    # 2. 已产生领用台账的项目不可删除
    p_line = org.ok(org.post("keeper", "/api/projects", {"code": "PDJ-REF-LINE", "name": "含台账项目"}))
    issue(org, ref, who="a1", project_id=p_line["id"])
    r_line = org.c.delete(f"/api/projects/{p_line['id']}", headers=org._h("admin"))
    assert r_line.status_code == 400
    detail = r_line.json()["detail"]
    assert "领料申请" in detail and "领用台账" in detail and "已结项" in detail
    assert _proj_exists(p_line["id"])


def test_project_batch_delete(org, ref):
    # 空列表拦截
    assert org.post("keeper", "/api/projects/batch-delete", {"ids": []}).status_code == 400

    p1 = org.ok(org.post("keeper", "/api/projects", {"code": "PDJ-B1", "name": "批删项目一"}))
    p2 = org.ok(org.post("keeper", "/api/projects", {"code": "PDJ-B2", "name": "批删项目二（已引用）"}))
    p3 = org.ok(org.post("keeper", "/api/projects", {"code": "PDJ-B3", "name": "批删项目三", "closed": True}))
    make_req(org, ref, who="a1", project_id=p2["id"])

    # 包含重复 ID 与不存在 ID，跳过已有业务记录的项目，删除其余项目
    res = org.ok(org.post("keeper", "/api/projects/batch-delete", {
        "ids": [p1["id"], p1["id"], p2["id"], p3["id"], 999999],
    }))
    assert res["deleted"] == 2
    assert len(res["skipped"]) == 1
    skip = res["skipped"][0]
    assert skip["id"] == p2["id"] and skip["code"] == "PDJ-B2" and "领料申请" in skip["reason"]

    assert not _proj_exists(p1["id"])
    assert _proj_exists(p2["id"])
    assert not _proj_exists(p3["id"])

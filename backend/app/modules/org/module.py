"""账号与组织模块装配声明。"""
from ...platform.registry import ModuleSpec
from .routes import router

MODULE = ModuleSpec(
    name="org",
    title="账号、组织与代理审核",
    routers=(router,),
    owned_tables=("users", "delegate"),
    depends_on=(),
)

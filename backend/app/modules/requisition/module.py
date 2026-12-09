"""领料申请与审核模块装配声明。"""
from ...platform.registry import ModuleSpec
from .routes import router

MODULE = ModuleSpec(
    name="requisition",
    title="领料申请与审核",
    routers=(router,),
    owned_tables=("requisition", "req_item"),
    depends_on=(),
)

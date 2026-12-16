"""领料申请与审核模块装配声明。"""
from ...platform.hooks import register_req_line_deleted_hook
from ...platform.registry import ModuleSpec
from .routes import router
from .services import requisition


def _on_startup() -> None:
    register_req_line_deleted_hook(requisition.on_line_deleted)


MODULE = ModuleSpec(
    name="requisition",
    title="领料申请与审核",
    routers=(router,),
    owned_tables=("requisition", "req_item"),
    depends_on=(),
    on_startup=_on_startup,
)

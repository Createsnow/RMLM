"""运维、待办、留证、审计与调度编排模块装配声明。"""
from ...platform.hooks import register_assignment_hook, register_line_changed_hook
from ...platform.registry import ModuleSpec
from .routes import router
from .services import todo_sweep


def _on_startup() -> None:
    register_line_changed_hook(todo_sweep.sweep_line)
    register_assignment_hook(todo_sweep.sync_assignments)


MODULE = ModuleSpec(
    name="ops",
    title="待办、留证照片、审计与定时任务编排",
    routers=(router,),
    owned_tables=(),
    depends_on=("org", "master", "requisition", "ledger", "recon", "erp", "disposal", "reports"),
    on_startup=_on_startup,
)

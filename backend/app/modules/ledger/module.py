"""领用台账与流转模块装配声明。"""
from ...platform.hooks import (
    register_manager_changed_hook,
    register_offboard_checker,
    register_req_lines_cleaner,
)
from ...platform.registry import ModuleSpec
from .routes import router
from .services import clearance, ledger, lineops


def _on_startup() -> None:
    register_offboard_checker(
        clearance.offboard_blockers,
        clearance.blockers_text,
        clearance.clearance_report,
    )
    register_manager_changed_hook(lineops.reassign_user_requests)
    register_req_lines_cleaner(ledger.delete_lines_for_requisition)


MODULE = ModuleSpec(
    name="ledger",
    title="领用台账、物料码与流转动作",
    routers=(router,),
    owned_tables=("ledger_line", "material_code", "event"),
    depends_on=(),
    on_startup=_on_startup,
)

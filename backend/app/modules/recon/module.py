"""对账与月末关账模块装配声明。"""
from ...platform.hooks import (
    register_assignment_hook, register_recon_refresh_hook, register_recon_view_filter, register_reversal_decided_hook,
)
from ...platform.registry import ModuleSpec
from .routes import router
from .services import recon


def _on_startup() -> None:
    register_assignment_hook(recon.sync_assignments)
    register_reversal_decided_hook(recon.run)
    register_recon_refresh_hook(recon.run)
    register_recon_view_filter(recon.build_view_filter)


MODULE = ModuleSpec(
    name="recon",
    title="单据对账与逐单/月末关账",
    routers=(router,),
    owned_tables=("doc_recon",),
    depends_on=(),
    on_startup=_on_startup,
)

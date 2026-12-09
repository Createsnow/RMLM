"""对账与月末关账模块装配声明。"""
from ...platform.hooks import register_reversal_decided_hook
from ...platform.registry import ModuleSpec
from .routes import router
from .services import recon


def _on_startup() -> None:
    register_reversal_decided_hook(recon.run)


MODULE = ModuleSpec(
    name="recon",
    title="对账、差异池与月末关账",
    routers=(router,),
    owned_tables=("recon_diff",),
    depends_on=(),
    on_startup=_on_startup,
)

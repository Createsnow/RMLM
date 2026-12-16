"""退库核销模块装配声明（良品退库与报废退库统一核销退库单 TL）。"""
from ...platform.hooks import register_event_alloc_cleaner
from ...platform.registry import ModuleSpec
from .routes import router
from .services import disposal


def _on_startup() -> None:
    register_event_alloc_cleaner(disposal.delete_allocs_by_events)


MODULE = ModuleSpec(
    name="disposal",
    title="退库核销（退库与报废统一核销退库单）",
    routers=(router,),
    owned_tables=("doc_alloc",),
    depends_on=("recon",),
    on_startup=_on_startup,
)

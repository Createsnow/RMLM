"""退库核销模块装配声明（良品退库与报废退库统一核销退库单 TL）。"""
from ...platform.registry import ModuleSpec
from .routes import router

MODULE = ModuleSpec(
    name="disposal",
    title="退库核销（退库与报废统一核销退库单）",
    routers=(router,),
    owned_tables=("doc_alloc",),
    depends_on=("recon",),
)

"""退库分摊与整件报废模块装配声明。"""
from ...platform.registry import ModuleSpec
from .routes import router

MODULE = ModuleSpec(
    name="disposal",
    title="退库分摊与报废核销",
    routers=(router,),
    owned_tables=("doc_alloc", "scrap_batch"),
    depends_on=("recon",),
)

"""ERP 单据镜像与开单绑定模块装配声明。"""
from ...platform.registry import ModuleSpec
from .routes import router

MODULE = ModuleSpec(
    name="erp",
    title="ERP 单据镜像、金蝶同步与开单绑定",
    routers=(router,),
    owned_tables=("erp_doc", "erp_line"),
    depends_on=("master", "requisition", "ledger", "recon"),
)

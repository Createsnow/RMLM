"""业务模块注册表：按拓扑依赖顺序声明全部 9 个业务模块。"""
from ..platform.registry import ModuleSpec
from .disposal.module import MODULE as disposal_module
from .erp.module import MODULE as erp_module
from .ledger.module import MODULE as ledger_module
from .master.module import MODULE as master_module
from .ops.module import MODULE as ops_module
from .org.module import MODULE as org_module
from .recon.module import MODULE as recon_module
from .reports.module import MODULE as reports_module
from .requisition.module import MODULE as requisition_module

ALL_MODULES: tuple[ModuleSpec, ...] = (
    org_module,
    master_module,
    requisition_module,
    ledger_module,
    recon_module,
    erp_module,
    disposal_module,
    reports_module,
    ops_module,
)

__all__ = ["ALL_MODULES"]

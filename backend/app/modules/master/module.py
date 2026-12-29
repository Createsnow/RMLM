"""基础资料与数据字典模块装配声明。"""
from ...platform.registry import ModuleSpec
from ...platform.hooks import register_assignment_hook
from .routes import router, sync_dict_approvals

MODULE = ModuleSpec(
    name="master",
    title="基础资料与数据字典",
    routers=(router,),
    owned_tables=("project", "material", "location", "dict_item"),
    depends_on=(),
    on_startup=lambda: register_assignment_hook(sync_dict_approvals),
)

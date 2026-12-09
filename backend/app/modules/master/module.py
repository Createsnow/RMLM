"""基础资料与数据字典模块装配声明。"""
from ...platform.registry import ModuleSpec
from .routes import router

MODULE = ModuleSpec(
    name="master",
    title="基础资料与数据字典",
    routers=(router,),
    owned_tables=("project", "material", "location", "dict_item"),
    depends_on=(),
)

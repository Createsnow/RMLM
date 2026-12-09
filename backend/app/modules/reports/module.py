"""看板、报表、历史基线与双轨抽查模块装配声明。"""
from ...platform.registry import ModuleSpec
from .routes import router

MODULE = ModuleSpec(
    name="reports",
    title="看板、统计报表、历史基线与双轨抽查",
    routers=(router,),
    owned_tables=("history_line",),
    depends_on=("ledger",),
)

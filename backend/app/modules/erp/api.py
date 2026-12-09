"""ERP 单据与开单绑定模块公开接口（供 ops 等模块单向调用）。"""
from .services.doc_sync import (
    apply_docs,
    auto_due,
    auto_settings,
    fetch_one,
    make_reader,
    quarter_sync,
    save_auto_settings,
    status,
    sync_docs,
)
from .services.erp import (
    auto_bind,
    bind,
    finance_approve,
    import_docs_xlsx,
    save_doc,
    set_posted,
    suggestions,
    unbind,
    warehouse_receive,
)

__all__ = [
    "apply_docs",
    "auto_bind",
    "auto_due",
    "auto_settings",
    "bind",
    "fetch_one",
    "finance_approve",
    "import_docs_xlsx",
    "make_reader",
    "quarter_sync",
    "save_auto_settings",
    "save_doc",
    "set_posted",
    "status",
    "suggestions",
    "sync_docs",
    "unbind",
    "warehouse_receive",
]

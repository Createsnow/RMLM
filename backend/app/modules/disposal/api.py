"""退库核销模块公开接口（供 ops 模块单向调用）。"""
from .services.disposal import _allocated, allocate, delete_allocs_by_events, pending_events

__all__ = ["_allocated", "allocate", "delete_allocs_by_events", "pending_events"]

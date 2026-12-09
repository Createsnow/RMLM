"""退库分摊与整件报废模块公开接口（供 ops 模块单向调用）。"""
from .services.disposal import _allocated, allocate, bind_batch, build_batches, pending_events

__all__ = ["_allocated", "allocate", "bind_batch", "build_batches", "pending_events"]

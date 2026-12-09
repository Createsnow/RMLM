"""跨模块复用的公共 Pydantic 输入模型。"""
from pydantic import BaseModel


class DecideIn(BaseModel):
    approve: bool
    note: str | None = None


class BatchIdsIn(BaseModel):
    ids: list[int]


class ActiveIn(BaseModel):
    active: bool


class NoteIn(BaseModel):
    note: str | None = None

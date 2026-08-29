from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

MemoryType = Literal["preference", "working_context", "goal", "decision"]
MemoryScopeType = Literal["user_global", "workspace"]
MemoryCandidateStatus = Literal["pending", "confirmed", "rejected"]


class ThreadSummaryRead(BaseModel):
    id: str
    conversation_id: str
    workspace_id: str
    summary: str
    covered_until_message_id: str
    covered_turn_count: int = Field(ge=0)
    version: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime


class MemoryCandidateRead(BaseModel):
    id: str
    workspace_id: str
    conversation_id: str
    source_message_id: str
    memory_type: MemoryType
    scope_type: MemoryScopeType
    content: str
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str
    status: MemoryCandidateStatus
    confirmed_memory_id: str | None
    created_at: datetime
    reviewed_at: datetime | None


class MemoryRead(BaseModel):
    id: str
    memory_type: MemoryType
    scope_type: MemoryScopeType
    scope_id: str | None
    content: str
    source_conversation_id: str | None
    source_message_id: str | None
    confidence: float = Field(ge=0.0, le=1.0)
    confirmed_at: datetime
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None
    supersedes_id: str | None
    superseded_by: str | None


class MemoryOverviewRead(BaseModel):
    workspace_id: str
    rollup_turn_interval: int
    memories: list[MemoryRead]
    pending_candidates: list[MemoryCandidateRead]
    recent_thread_summaries: list[ThreadSummaryRead]


class MemoryCandidateConfirm(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=36)
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    memory_type: MemoryType | None = None
    scope_type: MemoryScopeType | None = None

    @model_validator(mode="after")
    def normalize_optional_content(self) -> MemoryCandidateConfirm:
        if self.content is not None:
            cleaned = " ".join(self.content.split())
            if not cleaned:
                raise ValueError("memory content cannot be blank")
            self.content = cleaned
        return self


class MemoryCandidateReject(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=36)


class MemoryUpdate(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=36)
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    memory_type: MemoryType | None = None
    scope_type: MemoryScopeType | None = None

    @model_validator(mode="after")
    def require_change(self) -> MemoryUpdate:
        changed = {"content", "memory_type", "scope_type"} & self.model_fields_set
        if not changed:
            raise ValueError("at least one editable memory field must be supplied")
        if self.content is not None:
            cleaned = " ".join(self.content.split())
            if not cleaned:
                raise ValueError("memory content cannot be blank")
            self.content = cleaned
        return self


class RollupCandidate(BaseModel):
    memory_type: MemoryType
    scope_type: MemoryScopeType
    content: str = Field(min_length=1, max_length=4000)
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1, max_length=1000)


class RollupOutput(BaseModel):
    summary: str = Field(min_length=1, max_length=6000)
    candidates: list[RollupCandidate] = Field(default_factory=list, max_length=4)

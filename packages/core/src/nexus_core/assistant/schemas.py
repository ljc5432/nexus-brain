from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

AssistantMode = Literal["knowledge_only", "knowledge_plus_model"]
MessageRole = Literal["user", "assistant"]
MessageStatus = Literal["pending", "completed", "failed"]
AssistantStreamEventType = Literal[
    "started",
    "retrieval",
    "delta",
    "completed",
    "no_evidence",
    "error",
]


class ConversationCreate(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=36)
    title: str | None = Field(default=None, max_length=160)


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=160)


class ConversationRead(BaseModel):
    id: str
    workspace_id: str
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationList(BaseModel):
    items: list[ConversationRead]


class CitationRead(BaseModel):
    id: str
    message_id: str
    workspace_id: str
    document_id: str
    document_title: str
    chunk_id: str
    chunk_index: int
    ordinal: int = Field(ge=1)
    label: str
    page: int | None = Field(default=None, ge=1)
    element_id: str | None = None
    excerpt: str


class ConversationMessageRead(BaseModel):
    id: str
    conversation_id: str
    workspace_id: str
    role: MessageRole
    status: MessageStatus
    mode: AssistantMode
    content: str
    original_query: str | None
    retrieval_query: str | None
    generation_model_id: str | None
    error_code: str | None
    citations: list[CitationRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ConversationThreadRead(BaseModel):
    conversation: ConversationRead
    messages: list[ConversationMessageRead]


class AssistantMessageRequest(BaseModel):
    query: str = Field(min_length=1, max_length=20_000)
    mode: AssistantMode = "knowledge_only"
    max_output_tokens: int = Field(default=1800, ge=64, le=8192)
    temperature: float = Field(default=0.2, ge=0.0, le=1.5)
    retrieval_strategy: Literal["basic", "strong"] = "basic"


class QueryUnderstandingRead(BaseModel):
    original_query: str
    retrieval_query: str
    used_history: bool
    reason: str


class AssistantRetrievalRead(BaseModel):
    query_understanding: QueryUnderstandingRead
    has_workspace_evidence: bool
    evidence_reason: str
    dense_candidates: int = Field(ge=0)
    lexical_candidates: int = Field(ge=0)
    fused_candidates: int = Field(ge=0)
    total_ms: int = Field(ge=0)
    warnings: list[str] = Field(default_factory=list)
    strategy_id: str = "hybrid-rrf-v1"
    retrieval_queries: list[str] = Field(default_factory=list)


class AssistantStreamEvent(BaseModel):
    type: AssistantStreamEventType
    conversation_id: str
    user_message_id: str | None = None
    assistant_message_id: str | None = None
    delta: str | None = None
    retrieval: AssistantRetrievalRead | None = None
    message: ConversationMessageRead | None = None
    code: str | None = None
    message_text: str | None = None

    @model_validator(mode="after")
    def validate_payload(self) -> AssistantStreamEvent:
        if self.type == "delta" and self.delta is None:
            raise ValueError("delta event requires delta text")
        if self.type == "retrieval" and self.retrieval is None:
            raise ValueError("retrieval event requires retrieval metadata")
        if self.type in {"completed", "no_evidence"} and self.message is None:
            raise ValueError("completion event requires a persisted message")
        if self.type == "error" and self.code is None:
            raise ValueError("error event requires an error code")
        return self

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from nexus_core.retrieval.schemas import RetrievalResponse, RetrievedChunk


class StrongRetrievalRequest(BaseModel):
    """Bounded evidence collection, with the original query always retained.

    ``document_ids=None`` permits the workspace; an empty list permits no documents.
    Supplied ``queries`` are complementary queries and disable paid rewriting completely.
    ``max_queries`` is the remaining allowance for this call, not a per-run budget.
    """

    workspace_id: str = Field(min_length=1, max_length=36)
    query: str = Field(min_length=2, max_length=20_000)
    retrieval_query: str | None = Field(default=None, min_length=2, max_length=4000)
    generation_model_id: str | None = None
    document_ids: list[str] | None = Field(default=None, max_length=1000)
    queries: list[str] | None = Field(default=None, max_length=32)
    rewrite: bool = True
    max_queries: int = Field(default=4, ge=1, le=32)
    per_query_top_k: int = Field(default=16, ge=1, le=20)
    dense_limit: int = Field(default=40, ge=1, le=100)
    lexical_limit: int = Field(default=40, ge=1, le=100)
    neighbor_window: int = Field(default=1, ge=0, le=3)
    max_sources: int = Field(default=24, ge=1, le=100)
    max_context_chars: int = Field(default=36_000, ge=1_000, le=60_000)

    @field_validator("query", "retrieval_query")
    @classmethod
    def nonblank_query(cls, value: str | None) -> str | None:
        if value is not None and len(value.strip()) < 2:
            raise ValueError("query must contain at least two non-whitespace characters")
        return value

    @field_validator("queries")
    @classmethod
    def bounded_queries(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and any(not 2 <= len(value.strip()) <= 4000 for value in values):
            raise ValueError("each complementary query must contain 2 to 4000 characters")
        return values


class StrongRetrievalSource(BaseModel):
    source_id: str
    hit: RetrievedChunk
    context_role: Literal["retrieved_hit", "neighbor"]
    document_title: str


class StrongRetrievalResult(BaseModel):
    retrieval: RetrievalResponse
    sources: list[StrongRetrievalSource]
    trace: dict[str, Any]

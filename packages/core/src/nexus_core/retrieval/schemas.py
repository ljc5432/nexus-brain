from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

RetrievalChannel = Literal["dense", "lexical", "hybrid"]


class RetrievalRequest(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=36)
    query: str = Field(min_length=2, max_length=4000)
    document_ids: list[str] | None = Field(default=None, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    dense_limit: int = Field(default=20, ge=1, le=100)
    lexical_limit: int = Field(default=20, ge=1, le=100)
    neighbor_window: int = Field(default=1, ge=0, le=3)
    max_context_chars: int = Field(default=12_000, ge=1_000, le=60_000)


class RetrievedChunk(BaseModel):
    chunk_id: str
    document_id: str
    workspace_id: str
    chunk_index: int
    text: str
    char_count: int
    pages: list[int] = Field(default_factory=list)
    sheets: list[str] = Field(default_factory=list)
    cell_ranges: list[str] = Field(default_factory=list)
    heading_path: list[str] = Field(default_factory=list)
    element_ids: list[str] = Field(default_factory=list)
    parent_key: str | None = None
    dense_score: float | None = None
    lexical_score: float | None = None
    dense_rank: int | None = None
    lexical_rank: int | None = None
    fusion_score: float
    rerank_score: float
    final_rank: int


class ContextPassage(BaseModel):
    primary_chunk_id: str
    chunk_ids: list[str]
    document_id: str
    pages: list[int] = Field(default_factory=list)
    sheets: list[str] = Field(default_factory=list)
    heading_path: list[str] = Field(default_factory=list)
    parent_key: str | None = None
    text: str
    char_count: int = Field(ge=0)


class ContextBundle(BaseModel):
    passages: list[ContextPassage] = Field(default_factory=list)
    total_chars: int = Field(ge=0)
    truncated: bool = False


class RetrievalTrace(BaseModel):
    strategy_id: str
    reranker_id: str
    requested_top_k: int = Field(default=5, ge=1, le=20)
    dense_candidates: int = Field(ge=0)
    lexical_candidates: int = Field(ge=0)
    fused_candidates: int = Field(ge=0)
    final_candidates: int = Field(ge=0)
    dense_ms: int = Field(ge=0)
    lexical_ms: int = Field(ge=0)
    fusion_ms: int = Field(ge=0)
    rerank_ms: int = Field(ge=0)
    context_ms: int = Field(ge=0)
    total_ms: int = Field(ge=0)
    dense_error_code: str | None = None
    warnings: list[str] = Field(default_factory=list)


class RetrievalResponse(BaseModel):
    query: str
    workspace_id: str
    hits: list[RetrievedChunk]
    context: ContextBundle
    trace: RetrievalTrace


class GoldenQueryCase(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    query: str = Field(min_length=2, max_length=4000)
    relevant_chunk_ids: list[str] = Field(default_factory=list)
    relevant_document_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_relevance(self) -> GoldenQueryCase:
        if not self.relevant_chunk_ids and not self.relevant_document_ids:
            raise ValueError("golden query must define at least one relevant chunk or document")
        return self


class RetrievalBenchmarkRequest(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=36)
    cases: list[GoldenQueryCase] = Field(min_length=1, max_length=200)
    top_k: int = Field(default=5, ge=1, le=20)
    evaluation_top_k: int | None = Field(default=None, ge=1, le=20)


class RetrievalCaseMetrics(BaseModel):
    id: str
    recall_at_1: float = Field(ge=0.0, le=1.0)
    recall_at_3: float = Field(ge=0.0, le=1.0)
    recall_at_5: float = Field(ge=0.0, le=1.0)
    reciprocal_rank: float = Field(ge=0.0, le=1.0)
    ndcg_at_5: float = Field(ge=0.0, le=1.0)
    context_precision: float = Field(ge=0.0, le=1.0)
    first_relevant_rank: int | None = Field(default=None, ge=1)


class RetrievalBenchmarkSummary(BaseModel):
    evaluation_contract_version: str = "retrieval-eval-v2"
    requested_top_k: int = Field(ge=1, le=20)
    evaluated_top_k: int = Field(ge=1, le=20)
    case_count: int = Field(ge=1)
    recall_at_1: float = Field(ge=0.0, le=1.0)
    recall_at_3: float = Field(ge=0.0, le=1.0)
    recall_at_5: float = Field(ge=0.0, le=1.0)
    mrr: float = Field(ge=0.0, le=1.0)
    mrr_at_10: float | None = Field(default=None, ge=0.0, le=1.0)
    ndcg_at_5: float = Field(ge=0.0, le=1.0)
    context_precision: float = Field(ge=0.0, le=1.0)
    gate_recall_at_5_target: float = Field(default=0.85, ge=0.0, le=1.0)
    gate_pass: bool


class RetrievalBenchmarkResponse(BaseModel):
    workspace_id: str
    cases: list[RetrievalCaseMetrics]
    summary: RetrievalBenchmarkSummary

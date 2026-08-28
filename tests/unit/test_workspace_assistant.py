from __future__ import annotations

from nexus_core.assistant.citations import CitationSource, validate_answer_citations
from nexus_core.assistant.query_understanding import rewrite_query
from nexus_core.assistant.service import _assess_workspace_evidence
from nexus_core.retrieval.schemas import (
    ContextBundle,
    ContextPassage,
    RetrievalResponse,
    RetrievalTrace,
    RetrievedChunk,
)


def _response(
    *,
    dense_score: float | None,
    lexical_rank: int | None,
) -> RetrievalResponse:
    hit = RetrievedChunk(
        chunk_id="chunk-1",
        document_id="document-1",
        workspace_id="workspace-1",
        chunk_index=0,
        text="evidence",
        char_count=8,
        dense_score=dense_score,
        lexical_rank=lexical_rank,
        fusion_score=1.0,
        rerank_score=1.0,
        final_rank=1,
    )
    return RetrievalResponse(
        query="query",
        workspace_id="workspace-1",
        hits=[hit],
        context=ContextBundle(
            passages=[
                ContextPassage(
                    primary_chunk_id="chunk-1",
                    chunk_ids=["chunk-1"],
                    document_id="document-1",
                    text="evidence",
                    char_count=8,
                )
            ],
            total_chars=8,
        ),
        trace=RetrievalTrace(
            strategy_id="hybrid-rrf-v1",
            reranker_id="identity-v1",
            dense_candidates=1,
            lexical_candidates=1 if lexical_rank is not None else 0,
            fused_candidates=1,
            final_candidates=1,
            dense_ms=1,
            lexical_ms=1,
            fusion_ms=1,
            rerank_ms=1,
            context_ms=1,
            total_ms=5,
        ),
    )


def test_query_understanding_expands_short_follow_up() -> None:
    result = rewrite_query(
        "那为什么呢\uff1f",
        ["CTRE-VCRH 为什么要为不同目标设计不同 residual route\uff1f"],
    )
    assert result.used_history is True
    assert "CTRE-VCRH" in result.retrieval_query
    assert "那为什么呢\uff1f" in result.retrieval_query


def test_query_understanding_preserves_independent_query() -> None:
    result = rewrite_query(
        "请解释 Transformer 中 Queries、Keys 和 Values 的作用。",
        ["Earlier unrelated question"],
    )
    assert result.used_history is False
    assert result.retrieval_query == result.original_query


def test_evidence_gate_accepts_lexical_or_strong_dense_and_rejects_weak_dense() -> None:
    assert _assess_workspace_evidence(_response(dense_score=0.2, lexical_rank=1))[0] is True
    assert _assess_workspace_evidence(_response(dense_score=0.56, lexical_rank=None))[0] is True
    accepted, reason = _assess_workspace_evidence(_response(dense_score=0.3119, lexical_rank=None))
    assert accepted is False
    assert reason == "low-confidence-dense-only"


def test_citation_validator_removes_invented_markers_and_keeps_stable_source() -> None:
    source = CitationSource(
        ordinal=1,
        label="S1",
        document_id="document-1",
        document_title="Doc",
        chunk_id="chunk-1",
        chunk_index=0,
        page=2,
        element_id="e1",
        excerpt="Evidence",
        text="Evidence",
    )
    answer, used = validate_answer_citations(
        "Supported claim [S1]. Invented [S9].",
        [source],
        require_workspace_source=True,
    )
    assert "[S1]" in answer
    assert "[S9]" not in answer
    assert used == [source]


def test_citation_validator_adds_source_footer_when_grounded_answer_omits_marker() -> None:
    source = CitationSource(
        ordinal=1,
        label="S1",
        document_id="document-1",
        document_title="Doc",
        chunk_id="chunk-1",
        chunk_index=0,
        page=None,
        element_id=None,
        excerpt="Evidence",
        text="Evidence",
    )
    answer, used = validate_answer_citations(
        "Grounded answer without marker.",
        [source],
        require_workspace_source=True,
    )
    assert answer.endswith("来源\uff1a[S1]")
    assert used == [source]

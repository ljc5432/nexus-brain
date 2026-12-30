from __future__ import annotations

import json

import pytest
from nexus_core.retrieval.schemas import RetrievedChunk
from nexus_core.retrieval.strong import (
    fuse_query_rankings,
    prepare_queries,
    select_sources,
    source_block,
)
from nexus_core.retrieval.strong_schemas import StrongRetrievalRequest, StrongRetrievalSource
from pydantic import ValidationError


def _source(chunk_id: str, text: str, *, document_id: str = "doc") -> StrongRetrievalSource:
    return StrongRetrievalSource(
        source_id="",
        document_title="Notes",
        context_role="retrieved_hit",
        hit=RetrievedChunk(
            chunk_id=chunk_id,
            document_id=document_id,
            workspace_id="workspace",
            chunk_index=0,
            text=text,
            char_count=len(text),
            fusion_score=1,
            rerank_score=1,
            final_rank=1,
        ),
    )


def test_query_expansion_retains_original_and_bounds_untrusted_model_output() -> None:
    original = "  ARC training policy?  "
    queries, warning = prepare_queries(
        original,
        json.dumps(
            {
                "queries": [
                    "ARC training policy?",
                    None,
                    "x",
                    "FreeGAD anchors",
                    "arc TRAINING POLICY?",
                    "inference checkpoint",
                    "extra query that exceeds the allowance",
                ]
            }
        ),
        max_queries=3,
    )
    assert queries == [original, "FreeGAD anchors", "inference checkpoint"]
    assert warning == "some_rewrite_queries_rejected"
    assert prepare_queries(original, "not JSON")[0] == [original]
    assert prepare_queries(original, '{"queries":"wrong type"}')[0] == [original]
    assert prepare_queries(original, '["new query"]', max_queries=1)[0] == [original]


def test_rrf_repeated_hits_do_not_cast_multiple_votes_and_queries_stay_distinct() -> None:
    fused = fuse_query_rankings([["a", "a", "b"], ["b", "c"]])
    assert [row["chunk_id"] for row in fused] == ["b", "a", "c"]
    assert fused[0]["rrf_score"] == pytest.approx(1 / 62 + 1 / 61)
    assert fused[0]["query_ranks"] == {"0": 2, "1": 1}
    assert fuse_query_rankings([["b", "a"], ["a", "b"]])[0]["chunk_id"] == "b"


def test_whole_chunk_budget_skips_large_source_and_counts_wrappers() -> None:
    first = _source("large", "L" * 1200)
    second = _source("small", "entire small chunk")
    selected, trace = select_sources([first, second], max_sources=24, max_chars=400)
    assert [source.hit.chunk_id for source in selected] == ["small"]
    assert selected[0].hit.text == "entire small chunk"
    assert selected[0].source_id == "S1"
    assert trace["context_characters"] == len(source_block(selected[0]))
    assert trace["truncated_chunks"] == 0
    assert trace["excluded"] == [{"chunk_id": "large", "reason": "whole_chunk_context_budget"}]


def test_dedup_keeps_same_text_from_different_documents_and_honors_source_cap() -> None:
    candidates = [
        _source("one", "same text"),
        _source("duplicate", "same text"),
        _source("other-document", "same text", document_id="other"),
        _source("over-count", "different text"),
    ]
    selected, trace = select_sources(candidates, max_sources=2, max_chars=10_000)
    assert [source.hit.chunk_id for source in selected] == ["one", "other-document"]
    assert trace["excluded"] == [{"chunk_id": "over-count", "reason": "source_count_limit"}]


@pytest.mark.parametrize(
    "change",
    [
        {"max_queries": 0},
        {"queries": [" "]},
        {"queries": ["x" * 4001]},
        {"query": "  "},
        {"retrieval_query": "  "},
        {"max_context_chars": 999},
    ],
)
def test_request_rejects_unbounded_or_empty_work(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        StrongRetrievalRequest.model_validate(
            {
                "workspace_id": "workspace",
                "query": "original query",
                **change,
            }
        )

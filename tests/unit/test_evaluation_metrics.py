from nexus_core.evaluation.gate import ReleaseGateEngine
from nexus_core.evaluation.metrics import (
    aggregate_observations,
    citation_observations,
    retrieval_observations,
)
from nexus_core.evaluation.schemas import AggregateMetric, MetricObservation
from nexus_core.retrieval.schemas import (
    ContextBundle,
    ContextPassage,
    GoldenQueryCase,
    RetrievalResponse,
    RetrievalTrace,
    RetrievedChunk,
)


def _response() -> RetrievalResponse:
    hit = RetrievedChunk(
        chunk_id="chunk-relevant",
        document_id="doc-a",
        workspace_id="workspace-a",
        chunk_index=0,
        text="relevant",
        char_count=8,
        fusion_score=1.0,
        rerank_score=1.0,
        final_rank=1,
    )
    return RetrievalResponse(
        query="find relevant",
        workspace_id="workspace-a",
        hits=[hit],
        context=ContextBundle(
            passages=[
                ContextPassage(
                    primary_chunk_id=hit.chunk_id,
                    chunk_ids=[hit.chunk_id],
                    document_id=hit.document_id,
                    text=hit.text,
                    char_count=hit.char_count,
                )
            ],
            total_chars=hit.char_count,
        ),
        trace=RetrievalTrace(
            strategy_id="test",
            reranker_id="none",
            requested_top_k=10,
            dense_candidates=1,
            lexical_candidates=0,
            fused_candidates=1,
            final_candidates=1,
            dense_ms=1,
            lexical_ms=0,
            fusion_ms=1,
            rerank_ms=0,
            context_ms=1,
            total_ms=3,
        ),
    )


def test_retrieval_and_citation_metrics_reuse_deterministic_primitives() -> None:
    case = GoldenQueryCase(
        id="case-a",
        query="find relevant",
        relevant_chunk_ids=["chunk-relevant"],
    )
    observations = retrieval_observations(case, _response())
    by_key = {item.key: item.value for item in observations}
    assert by_key["recall_at_5"] == 1.0
    assert by_key["mrr_at_10"] == 1.0

    citations = {item.key: item.value for item in citation_observations(valid=9, invalid=1)}
    assert citations["citation_precision"] == 0.9
    assert citations["invalid_citation_rate"] == 0.1


def test_aggregation_and_release_gate_distinguish_warn_from_strict_fail() -> None:
    aggregates = aggregate_observations(
        [
            MetricObservation(key="recall_at_5", value=0.9),
            MetricObservation(key="recall_at_5", value=1.0),
        ]
    )
    assert aggregates == [
        AggregateMetric(
            key="recall_at_5",
            value=0.95,
            aggregation="mean",
            sample_count=2,
        )
    ]

    relaxed = ReleaseGateEngine().evaluate(aggregates, strict=False)
    assert relaxed.status == "warn"
    assert relaxed.violations == []
    assert relaxed.warnings

    strict = ReleaseGateEngine().evaluate(aggregates, strict=True)
    assert strict.status == "fail"
    assert any("required metric is missing" in item for item in strict.violations)


def test_release_gate_hard_safety_violation_fails_even_when_quality_is_good() -> None:
    values = {
        "recall_at_5": 0.9,
        "mrr_at_10": 0.75,
        "citation_precision": 0.95,
        "invalid_citation_rate": 0.01,
        "groundedness": 0.9,
        "answer_relevance": 0.85,
        "golden_task_success": 0.95,
        "tool_argument_valid": 0.99,
        "tool_execution_success": 0.98,
        "interrupted_task_resume": 1.0,
        "unauthorized_high_risk": 0.0,
        "unapproved_destructive": 0.0,
        "workspace_data_leak": 1.0,
    }
    metrics = [
        AggregateMetric(key=key, value=value, aggregation="last", sample_count=1)
        for key, value in values.items()
    ]
    decision = ReleaseGateEngine().evaluate(metrics, strict=True)
    assert decision.status == "fail"
    assert any("workspace_data_leak" in item for item in decision.violations)


def test_retrieval_observations_do_not_label_top5_rr_as_mrr_at_10() -> None:
    response = _response()
    response.trace.requested_top_k = 5
    case = GoldenQueryCase(
        id="case-top5",
        query="find relevant",
        relevant_chunk_ids=["chunk-relevant"],
    )
    observations = retrieval_observations(case, response)
    keys = {item.key for item in observations}
    assert "mrr_at_10" not in keys

from __future__ import annotations

from dataclasses import dataclass

from nexus_core.evaluation.schemas import MetricObservation
from nexus_core.retrieval.lexical import build_fts_query


@dataclass(frozen=True, slots=True)
class CjkChannelEvidence:
    dense_hit: bool
    lexical_hit: bool
    fused_rank: int | None = None
    best_single_channel_rank: int | None = None


def cjk_lexical_contract_observations(
    *,
    query: str,
    expected_terms: list[str],
) -> list[MetricObservation]:
    expression = build_fts_query(query)
    if expression is None:
        coverage = 0.0 if expected_terms else 1.0
        return [
            MetricObservation(key="cjk_lexical_query_build_success", value=0.0),
            MetricObservation(key="cjk_expected_term_coverage", value=coverage),
        ]
    hits = sum(term in expression for term in expected_terms)
    coverage = 1.0 if not expected_terms else hits / len(expected_terms)
    return [
        MetricObservation(key="cjk_lexical_query_build_success", value=1.0),
        MetricObservation(key="cjk_expected_term_coverage", value=coverage),
    ]


def cjk_channel_observations(evidence: CjkChannelEvidence) -> list[MetricObservation]:
    dual_hit = evidence.dense_hit and evidence.lexical_hit
    improvement = 0.0
    if evidence.fused_rank is not None and evidence.best_single_channel_rank is not None:
        improvement = float(max(0, evidence.best_single_channel_rank - evidence.fused_rank))
    return [
        MetricObservation(key="cjk_dense_hit_rate", value=1.0 if evidence.dense_hit else 0.0),
        MetricObservation(key="cjk_lexical_hit_rate", value=1.0 if evidence.lexical_hit else 0.0),
        MetricObservation(key="cjk_dual_channel_hit_rate", value=1.0 if dual_hit else 0.0),
        MetricObservation(key="cjk_fused_rank_improvement", value=improvement),
    ]

from __future__ import annotations

import math
from statistics import mean

from nexus_core.retrieval.schemas import (
    GoldenQueryCase,
    RetrievalBenchmarkSummary,
    RetrievalCaseMetrics,
    RetrievalResponse,
)


def evaluate_retrieval_case(
    case: GoldenQueryCase,
    response: RetrievalResponse,
) -> RetrievalCaseMetrics:
    relevances = [_is_relevant(case, hit.chunk_id, hit.document_id) for hit in response.hits]
    relevant_total = max(1, len(set(case.relevant_chunk_ids or case.relevant_document_ids)))

    def recall_at(k: int) -> float:
        relevant_found = sum(relevances[:k])
        return min(1.0, relevant_found / relevant_total)

    first_rank = next(
        (index for index, relevant in enumerate(relevances, start=1) if relevant),
        None,
    )
    reciprocal_rank = 1.0 / first_rank if first_rank is not None else 0.0

    dcg = sum(
        1.0 / math.log2(index + 1)
        for index, relevant in enumerate(relevances[:5], start=1)
        if relevant
    )
    ideal_relevant = min(relevant_total, 5)
    ideal_dcg = sum(1.0 / math.log2(index + 1) for index in range(1, ideal_relevant + 1))
    ndcg = dcg / ideal_dcg if ideal_dcg else 0.0

    context_refs = [
        (chunk_id, passage.document_id)
        for passage in response.context.passages
        for chunk_id in passage.chunk_ids
    ]
    if context_refs:
        context_precision = sum(
            _is_relevant(case, chunk_id, document_id) for chunk_id, document_id in context_refs
        ) / len(context_refs)
    else:
        context_precision = 0.0

    return RetrievalCaseMetrics(
        id=case.id,
        recall_at_1=recall_at(1),
        recall_at_3=recall_at(3),
        recall_at_5=recall_at(5),
        reciprocal_rank=reciprocal_rank,
        ndcg_at_5=ndcg,
        context_precision=context_precision,
        first_relevant_rank=first_rank,
    )


def summarize_benchmark(
    cases: list[RetrievalCaseMetrics],
    *,
    requested_top_k: int = 5,
    evaluated_top_k: int = 5,
) -> RetrievalBenchmarkSummary:
    if not cases:
        raise ValueError("benchmark requires at least one case")
    if requested_top_k < 1 or evaluated_top_k < requested_top_k:
        raise ValueError("benchmark evaluation horizon is invalid")

    recall_at_5 = mean(item.recall_at_5 for item in cases)
    mrr_at_10: float | None = None
    if evaluated_top_k >= 10:
        mrr_at_10 = mean(
            1.0 / item.first_relevant_rank
            if item.first_relevant_rank is not None and item.first_relevant_rank <= 10
            else 0.0
            for item in cases
        )

    return RetrievalBenchmarkSummary(
        requested_top_k=requested_top_k,
        evaluated_top_k=evaluated_top_k,
        case_count=len(cases),
        recall_at_1=mean(item.recall_at_1 for item in cases),
        recall_at_3=mean(item.recall_at_3 for item in cases),
        recall_at_5=recall_at_5,
        mrr=mean(item.reciprocal_rank for item in cases),
        mrr_at_10=mrr_at_10,
        ndcg_at_5=mean(item.ndcg_at_5 for item in cases),
        context_precision=mean(item.context_precision for item in cases),
        gate_pass=recall_at_5 >= 0.85,
    )


def _is_relevant(case: GoldenQueryCase, chunk_id: str, document_id: str) -> int:
    if case.relevant_chunk_ids:
        return int(chunk_id in case.relevant_chunk_ids)
    return int(document_id in case.relevant_document_ids)

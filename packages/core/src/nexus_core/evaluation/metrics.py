from __future__ import annotations

from collections import defaultdict
from statistics import mean

from nexus_core.evaluation.schemas import AggregateMetric, MetricObservation
from nexus_core.retrieval.evaluation import evaluate_retrieval_case
from nexus_core.retrieval.schemas import GoldenQueryCase, RetrievalResponse


def retrieval_observations(
    case: GoldenQueryCase,
    response: RetrievalResponse,
) -> list[MetricObservation]:
    metrics = evaluate_retrieval_case(case, response)
    observations = [
        MetricObservation(key="recall_at_1", value=metrics.recall_at_1),
        MetricObservation(key="recall_at_3", value=metrics.recall_at_3),
        MetricObservation(key="recall_at_5", value=metrics.recall_at_5),
        MetricObservation(key="ndcg_at_5", value=metrics.ndcg_at_5),
        MetricObservation(key="context_precision", value=metrics.context_precision),
    ]
    if response.trace.requested_top_k >= 10:
        mrr_at_10 = (
            metrics.reciprocal_rank
            if metrics.first_relevant_rank is not None and metrics.first_relevant_rank <= 10
            else 0.0
        )
        observations.append(MetricObservation(key="mrr_at_10", value=mrr_at_10))
    return observations


def citation_observations(*, valid: int, invalid: int) -> list[MetricObservation]:
    if valid < 0 or invalid < 0:
        raise ValueError("citation counts must be non-negative")
    total = valid + invalid
    precision = 1.0 if total == 0 else valid / total
    invalid_rate = 0.0 if total == 0 else invalid / total
    return [
        MetricObservation(key="citation_precision", value=precision),
        MetricObservation(key="invalid_citation_rate", value=invalid_rate),
    ]


def aggregate_observations(observations: list[MetricObservation]) -> list[AggregateMetric]:
    grouped: dict[str, list[MetricObservation]] = defaultdict(list)
    for observation in observations:
        grouped[observation.key].append(observation)

    aggregates: list[AggregateMetric] = []
    for key in sorted(grouped):
        items = grouped[key]
        modes = {item.aggregation for item in items}
        if len(modes) != 1:
            raise ValueError(f"metric {key} mixes aggregation modes")
        mode = items[0].aggregation
        values = [item.value for item in items]
        if mode == "mean":
            value = mean(values)
        elif mode == "sum":
            value = sum(values)
        elif mode == "min":
            value = min(values)
        elif mode == "max":
            value = max(values)
        else:
            value = values[-1]
        aggregates.append(
            AggregateMetric(
                key=key,
                value=float(value),
                aggregation=mode,
                sample_count=len(values),
            )
        )
    return aggregates

from __future__ import annotations

from nexus_core.errors import ApiError
from nexus_core.evaluation.repository import EvalMetricResultRepository, EvalRunRepository
from nexus_core.evaluation.schemas import EvalComparison, MetricComparison
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import utc_now


class EvaluationComparator:
    def __init__(self, *, storage: StorageRuntime) -> None:
        self.storage = storage

    def compare(self, baseline_run_id: str, candidate_run_id: str) -> EvalComparison:
        with self.storage.session() as session:
            runs = EvalRunRepository(session)
            baseline = runs.get(baseline_run_id)
            candidate = runs.get(candidate_run_id)
            if baseline is None or candidate is None:
                raise ApiError(
                    code="EVAL_RUN_NOT_FOUND",
                    message="One or both evaluation runs do not exist.",
                    status_code=404,
                )
            if (
                baseline.dataset_id != candidate.dataset_id
                or baseline.dataset_version != candidate.dataset_version
                or baseline.dataset_fingerprint != candidate.dataset_fingerprint
            ):
                raise ApiError(
                    code="EVAL_DATASET_MISMATCH",
                    message="Baseline and candidate must use the exact same dataset snapshot.",
                    status_code=409,
                )
            metrics = EvalMetricResultRepository(session)
            baseline_metrics = {
                row.metric_key: row.value
                for row in metrics.list_for_run(baseline_run_id, scope="aggregate")
            }
            candidate_metrics = {
                row.metric_key: row.value
                for row in metrics.list_for_run(candidate_run_id, scope="aggregate")
            }

        keys = sorted(set(baseline_metrics) | set(candidate_metrics))
        return EvalComparison(
            baseline_run_id=baseline_run_id,
            candidate_run_id=candidate_run_id,
            metrics=[
                MetricComparison(
                    metric_key=key,
                    baseline=baseline_metrics.get(key),
                    candidate=candidate_metrics.get(key),
                    delta=(
                        None
                        if key not in baseline_metrics or key not in candidate_metrics
                        else candidate_metrics[key] - baseline_metrics[key]
                    ),
                )
                for key in keys
            ],
            created_at=utc_now(),
        )

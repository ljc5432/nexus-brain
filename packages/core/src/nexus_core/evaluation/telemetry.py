from __future__ import annotations

from dataclasses import dataclass
from math import ceil

from nexus_core.evaluation.schemas import MetricObservation
from nexus_core.observability.schemas import DiagnosticEventRead

_FINAL_EVENTS = {"model.generate_structured.completed", "model.generate_structured.failed"}


@dataclass(frozen=True, slots=True)
class StructuredOutputTelemetryReport:
    call_count: int
    completed_count: int
    failed_count: int
    empty_failure_count: int
    invalid_failure_count: int
    retry_count: int
    metrics: tuple[MetricObservation, ...]


class StructuredOutputTelemetryEvaluator:
    """Compute S10 structured-output reliability and latency metrics from S6 events."""

    def evaluate(
        self,
        events: list[DiagnosticEventRead],
        *,
        schema_name: str | None = None,
    ) -> StructuredOutputTelemetryReport:
        finals = [
            event
            for event in events
            if event.event in _FINAL_EVENTS
            and (schema_name is None or event.attributes.get("schema_name") == schema_name)
        ]
        completed = [event for event in finals if event.event.endswith(".completed")]
        failed = [event for event in finals if event.event.endswith(".failed")]
        empty = [event for event in failed if event.error_code == "MODEL_STRUCTURED_OUTPUT_EMPTY"]
        invalid = [
            event for event in failed if event.error_code == "MODEL_STRUCTURED_OUTPUT_INVALID"
        ]
        retries = [
            event
            for event in events
            if event.event == "model.generate_structured.retry"
            and (schema_name is None or event.attributes.get("schema_name") == schema_name)
        ]
        total = len(finals)
        first_attempt_success = sum(
            int(event.attributes.get("structured_retries", 0)) == 0 for event in completed
        )
        retry_success = sum(
            int(event.attributes.get("structured_retries", 0)) > 0 for event in completed
        )
        latency_values = sorted(
            event.duration_ms for event in finals if event.duration_ms is not None
        )

        metrics = (
            MetricObservation(
                key="structured_output_first_attempt_success_rate",  # pragma: allowlist secret
                value=_rate(first_attempt_success, total),
            ),
            MetricObservation(
                key="structured_output_retry_success_rate",
                value=_rate(retry_success, total),
            ),
            MetricObservation(
                key="structured_output_final_failure_rate",
                value=_rate(len(failed), total),
            ),
            MetricObservation(
                key="structured_output_empty_failure_rate",
                value=_rate(len(empty), total),
            ),
            MetricObservation(
                key="structured_output_invalid_failure_rate",
                value=_rate(len(invalid), total),
            ),
            MetricObservation(
                key="structured_output_latency_p50_ms",
                value=float(_percentile(latency_values, 0.50)),
            ),
            MetricObservation(
                key="structured_output_latency_p95_ms",
                value=float(_percentile(latency_values, 0.95)),
            ),
            MetricObservation(
                key="structured_output_latency_p99_ms",
                value=float(_percentile(latency_values, 0.99)),
            ),
            MetricObservation(
                key="structured_output_latency_max_ms",
                value=float(max(latency_values, default=0)),
            ),
        )
        return StructuredOutputTelemetryReport(
            call_count=total,
            completed_count=len(completed),
            failed_count=len(failed),
            empty_failure_count=len(empty),
            invalid_failure_count=len(invalid),
            retry_count=len(retries),
            metrics=metrics,
        )


def _rate(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return numerator / denominator


def _percentile(values: list[int], percentile: float) -> int:
    if not values:
        return 0
    rank = max(1, ceil(percentile * len(values)))
    return values[min(rank - 1, len(values) - 1)]

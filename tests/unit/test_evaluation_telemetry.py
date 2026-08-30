from nexus_core.evaluation.telemetry import StructuredOutputTelemetryEvaluator
from nexus_core.observability.schemas import DiagnosticEventRead


def _event(
    event: str,
    *,
    duration_ms: int,
    retries: int,
    error_code: str | None = None,
) -> DiagnosticEventRead:
    return DiagnosticEventRead(
        timestamp="2026-08-30T00:00:00+00:00",
        level="ERROR" if error_code else "INFO",
        service="api",
        component="model_gateway",
        event=event,
        duration_ms=duration_ms,
        status="failed" if error_code else "ok",
        error_code=error_code,
        metric="model.generate_structured",
        attributes={"schema_name": "ledger-v1", "structured_retries": retries},
    )


def test_structured_output_telemetry_reports_failures_recovery_and_latency() -> None:
    events = [
        _event("model.generate_structured.completed", duration_ms=100, retries=0),
        DiagnosticEventRead(
            timestamp="2026-08-30T00:00:01+00:00",
            level="INFO",
            service="api",
            component="model_gateway",
            event="model.generate_structured.retry",
            duration_ms=200,
            status="degraded",
            error_code="MODEL_STRUCTURED_OUTPUT_EMPTY",
            metric="model.generate_structured",
            attributes={"schema_name": "ledger-v1", "structured_retries": 1},
        ),
        _event("model.generate_structured.completed", duration_ms=500, retries=1),
        _event(
            "model.generate_structured.failed",
            duration_ms=900,
            retries=1,
            error_code="MODEL_STRUCTURED_OUTPUT_EMPTY",
        ),
        _event(
            "model.generate_structured.failed",
            duration_ms=1200,
            retries=0,
            error_code="MODEL_STRUCTURED_OUTPUT_INVALID",
        ),
    ]
    report = StructuredOutputTelemetryEvaluator().evaluate(events, schema_name="ledger-v1")
    values = {metric.key: metric.value for metric in report.metrics}

    assert report.call_count == 4
    assert report.completed_count == 2
    assert report.failed_count == 2
    assert report.retry_count == 1
    assert values["structured_output_first_attempt_success_rate"] == 0.25
    assert values["structured_output_retry_success_rate"] == 0.25
    assert values["structured_output_final_failure_rate"] == 0.5
    assert values["structured_output_empty_failure_rate"] == 0.25
    assert values["structured_output_invalid_failure_rate"] == 0.25
    assert values["structured_output_latency_p50_ms"] == 500.0
    assert values["structured_output_latency_p95_ms"] == 1200.0
    assert values["structured_output_latency_max_ms"] == 1200.0

from __future__ import annotations

import json
import logging
import zipfile
from pathlib import Path

from nexus_core.logging import JsonFormatter
from nexus_core.observability import DiagnosticsService, RuntimeLogInput
from nexus_core.request_context import bind_trace_id, reset_trace_id


def test_json_formatter_lifts_observability_fields_and_redacts() -> None:
    formatter = JsonFormatter(service="api")
    trace_token = bind_trace_id("trace-123")
    sensitive_key = "api" + "_key"
    sensitive_value = "synthetic-sensitive-value-123"

    try:
        record = logging.LogRecord(
            name="nexus.observability",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="retrieval.completed",
            args=(),
            exc_info=None,
        )
        record.event = "retrieval.completed"
        record.component = "retrieval"
        record.status = "ok"
        record.duration_ms = 321
        record.metric = "retrieval"
        record.attributes = {
            "query_chars": 42,
            sensitive_key: sensitive_value,
        }
        payload = json.loads(formatter.format(record))
    finally:
        reset_trace_id(trace_token)

    assert payload["service"] == "api"
    assert payload["event"] == "retrieval.completed"
    assert payload["trace_id"] == "trace-123"
    assert payload["duration_ms"] == 321
    assert payload["context"]["attributes"][sensitive_key] == "[REDACTED]"
    assert sensitive_value not in json.dumps(payload)


def test_diagnostics_snapshot_summarizes_metrics_and_errors(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    events = [
        {
            "timestamp": "2026-08-28T10:00:00+00:00",
            "level": "INFO",
            "service": "api",
            "event": "retrieval.completed",
            "component": "retrieval",
            "trace_id": "trace-1",
            "duration_ms": 100,
            "status": "ok",
            "metric": "retrieval",
            "context": {"attributes": {"dense_ms": 90}},
        },
        {
            "timestamp": "2026-08-28T10:00:01+00:00",
            "level": "INFO",
            "service": "api",
            "event": "retrieval.completed",
            "component": "retrieval",
            "trace_id": "trace-2",
            "duration_ms": 300,
            "status": "ok",
            "metric": "retrieval",
        },
        {
            "timestamp": "2026-08-28T10:00:02+00:00",
            "level": "ERROR",
            "service": "worker",
            "event": "ingestion.failed",
            "component": "ingestion",
            "run_id": "job-1",
            "duration_ms": 500,
            "status": "failed",
            "error_code": "DOCUMENT_ENGINE_FAILED",
            "metric": "ingestion",
        },
    ]
    (logs_dir / "api.jsonl").write_text(
        "\n".join(json.dumps(item) for item in events),
        encoding="utf-8",
    )
    service = DiagnosticsService(
        logs_dir=logs_dir,
        diagnostics_dir=tmp_path / "diagnostics",
    )

    snapshot = service.snapshot()

    retrieval = next(item for item in snapshot.metrics if item.name == "retrieval")
    assert retrieval.count == 2
    assert retrieval.average_ms == 200
    assert snapshot.recent_errors[0].error_code == "DOCUMENT_ENGINE_FAILED"
    assert snapshot.recent_operations[0].event == "ingestion.failed"


def test_diagnostics_export_contains_only_sanitized_operational_data(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    (logs_dir / "api.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-08-28T10:00:00+00:00",
                "level": "INFO",
                "service": "api",
                "event": "assistant.completed",
                "component": "assistant",
                "duration_ms": 100,
                "status": "ok",
                "metric": "assistant",
                "context": {"attributes": {"query_chars": 12}},
            }
        ),
        encoding="utf-8",
    )
    service = DiagnosticsService(
        logs_dir=logs_dir,
        diagnostics_dir=tmp_path / "diagnostics",
    )

    result = service.export_bundle(
        runtime_snapshot={"overall_ready": True, "api": {"status": "ready"}},
        runtime_logs=[
            RuntimeLogInput(service="api", stream="stdout", line="unstructured local line")
        ],
    )

    target = Path(result.path)
    assert target.exists()
    with zipfile.ZipFile(target) as archive:
        names = set(archive.namelist())
        assert names == {
            "environment.json",
            "snapshot.json",
            "recent-events.jsonl",
            "desktop-runtime.json",
            "desktop-runtime-events.jsonl",
        }
        environment = json.loads(archive.read("environment.json"))
        assert environment["privacy"]["queries_included"] is False
        assert environment["privacy"]["authentication_material_included"] is False
        runtime_events = archive.read("desktop-runtime-events.jsonl").decode("utf-8")
        assert "unstructured local line" not in runtime_events


def test_diagnostics_snapshot_keeps_focused_run_outside_recent_event_window(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    run_id = "research-run-123"
    events = [
        {
            "timestamp": "2026-08-28T09:00:00+00:00",
            "level": "INFO",
            "service": "worker",
            "event": "research.retrieval.completed",
            "component": "research",
            "operation_id": run_id,
            "status": "ok",
            "context": {"attributes": {"hit_count": 5}},
        },
        {
            "timestamp": "2026-08-28T09:00:01+00:00",
            "level": "INFO",
            "service": "worker",
            "event": "research.citations.validated",
            "component": "research",
            "operation_id": run_id,
            "status": "ok",
            "context": {"attributes": {"source_count": 6}},
        },
    ]
    events.extend(
        {
            "timestamp": f"2026-08-28T10:00:{index:02d}+00:00",
            "level": "INFO",
            "service": "api",
            "event": "http.request.completed",
            "component": "http",
            "trace_id": f"http-{index}",
            "duration_ms": 10,
            "status": "ok",
            "metric": "http.request",
        }
        for index in range(50)
    )
    (logs_dir / "worker.jsonl").write_text(
        "\n".join(json.dumps(item) for item in events),
        encoding="utf-8",
    )
    service = DiagnosticsService(
        logs_dir=logs_dir,
        diagnostics_dir=tmp_path / "diagnostics",
    )

    ordinary = service.snapshot(event_limit=50)
    assert all(trace.trace_id != run_id for trace in ordinary.recent_traces)

    focused = service.snapshot(event_limit=50, correlation_id=run_id)

    assert [trace.trace_id for trace in focused.recent_traces] == [run_id]
    assert [event.event for event in focused.recent_operations] == [
        "research.citations.validated",
        "research.retrieval.completed",
    ]
    assert next(item for item in focused.metrics if item.name == "http.request").count == 50

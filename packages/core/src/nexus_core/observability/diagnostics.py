from __future__ import annotations

import hashlib
import json
import platform
import zipfile
from collections import defaultdict
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nexus_core.logging import sanitize
from nexus_core.observability.retention import (
    DEFAULT_CLEANUP_INTERVAL_SECONDS,
    DEFAULT_DIAGNOSTICS_MAX_EXPORTS,
    DEFAULT_DIAGNOSTICS_RETENTION_DAYS,
    DEFAULT_LOG_RETENTION_DAYS,
    cleanup_diagnostic_exports,
)
from nexus_core.observability.schemas import (
    DiagnosticEventRead,
    DiagnosticsExportRead,
    DiagnosticsSnapshotRead,
    LogRetentionRead,
    MetricSummaryRead,
    RuntimeLogInput,
    TraceSummaryRead,
)

_DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024
_DEFAULT_BACKUP_COUNT = 5
_OPERATION_SUFFIXES = (".completed", ".failed", ".no_evidence")


class DiagnosticsService:
    """Read local structured events and build privacy-safe diagnostic snapshots/bundles."""

    def __init__(
        self,
        *,
        logs_dir: Path,
        diagnostics_dir: Path,
        max_file_bytes: int = _DEFAULT_MAX_FILE_BYTES,
        backup_count: int = _DEFAULT_BACKUP_COUNT,
        log_retention_days: int = DEFAULT_LOG_RETENTION_DAYS,
        diagnostics_retention_days: int = DEFAULT_DIAGNOSTICS_RETENTION_DAYS,
        diagnostics_max_exports: int = DEFAULT_DIAGNOSTICS_MAX_EXPORTS,
        cleanup_interval_seconds: int = DEFAULT_CLEANUP_INTERVAL_SECONDS,
    ) -> None:
        self.logs_dir = logs_dir
        self.diagnostics_dir = diagnostics_dir
        self.max_file_bytes = max_file_bytes
        self.backup_count = backup_count
        self.log_retention_days = log_retention_days
        self.diagnostics_retention_days = diagnostics_retention_days
        self.diagnostics_max_exports = diagnostics_max_exports
        self.cleanup_interval_seconds = cleanup_interval_seconds

    def snapshot(
        self,
        *,
        event_limit: int = 500,
        operation_limit: int = 80,
        correlation_id: str | None = None,
    ) -> DiagnosticsSnapshotRead:
        events = self.read_events(limit=event_limit)
        detail_events = (
            self.read_correlated_events(correlation_id, limit=event_limit)
            if correlation_id is not None
            else events
        )
        if correlation_id is not None:
            operations = detail_events[:operation_limit]
        else:
            operations = [
                event
                for event in detail_events
                if event.duration_ms is not None and event.event.endswith(_OPERATION_SUFFIXES)
            ][:operation_limit]
        errors = [
            event
            for event in detail_events
            if event.status == "failed" or event.error_code is not None or event.level == "ERROR"
        ][:50]
        return DiagnosticsSnapshotRead(
            generated_at=datetime.now(UTC).isoformat(),
            log_directory=str(self.logs_dir),
            retention=LogRetentionRead(
                max_file_bytes=self.max_file_bytes,
                backup_count=self.backup_count,
                log_retention_days=self.log_retention_days,
                diagnostics_retention_days=self.diagnostics_retention_days,
                diagnostics_max_exports=self.diagnostics_max_exports,
                cleanup_interval_seconds=self.cleanup_interval_seconds,
            ),
            recent_traces=_summarize_traces(detail_events),
            recent_operations=operations,
            recent_errors=errors,
            metrics=_summarize_metrics(events),
        )

    def read_events(self, *, limit: int = 500) -> list[DiagnosticEventRead]:
        if not self.logs_dir.exists():
            return []
        parsed: list[DiagnosticEventRead] = []
        for path in sorted(
            self.logs_dir.glob("*.jsonl*"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        ):
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                event = _parse_event(line)
                if event is not None:
                    parsed.append(event)
            if len(parsed) >= limit * 2:
                break
        parsed.sort(key=lambda item: item.timestamp, reverse=True)
        return parsed[:limit]

    def read_correlated_events(
        self,
        correlation_id: str,
        *,
        limit: int = 500,
    ) -> list[DiagnosticEventRead]:
        if not self.logs_dir.exists():
            return []
        parsed: list[DiagnosticEventRead] = []
        for path in sorted(
            self.logs_dir.glob("*.jsonl*"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        ):
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                event = _parse_event(line)
                if event is None:
                    continue
                if correlation_id in {event.trace_id, event.run_id, event.operation_id}:
                    parsed.append(event)
                    if len(parsed) >= limit:
                        break
            if len(parsed) >= limit:
                break
        parsed.sort(key=lambda item: item.timestamp, reverse=True)
        return parsed[:limit]

    def export_bundle(
        self,
        *,
        event_limit: int = 1000,
        runtime_snapshot: dict[str, Any] | None = None,
        runtime_logs: list[RuntimeLogInput] | None = None,
    ) -> DiagnosticsExportRead:
        self.diagnostics_dir.mkdir(parents=True, exist_ok=True)
        events = self.read_events(limit=event_limit)
        snapshot = self.snapshot(event_limit=event_limit)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        filename = f"nexus-diagnostics-{stamp}.zip"
        target = self.diagnostics_dir / filename
        environment = sanitize(
            {
                "generated_at": datetime.now(UTC).isoformat(),
                "python": platform.python_version(),
                "platform": platform.platform(),
                "machine": platform.machine(),
                "event_count": len(events),
                "privacy": {
                    "queries_included": False,
                    "prompts_included": False,
                    "responses_included": False,
                    "document_content_included": False,
                    "authentication_material_included": False,
                    "raw_runtime_log_content_included": False,
                },
            }
        )
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "environment.json",
                json.dumps(environment, ensure_ascii=False, indent=2),
            )
            archive.writestr(
                "snapshot.json",
                snapshot.model_dump_json(indent=2),
            )
            archive.writestr(
                "recent-events.jsonl",
                "\n".join(item.model_dump_json() for item in events),
            )
            if runtime_snapshot is not None:
                archive.writestr(
                    "desktop-runtime.json",
                    json.dumps(sanitize(runtime_snapshot), ensure_ascii=False, indent=2),
                )
            if runtime_logs:
                archive.writestr(
                    "desktop-runtime-events.jsonl",
                    "\n".join(
                        json.dumps(_runtime_log_summary(item), ensure_ascii=False)
                        for item in runtime_logs[-300:]
                    ),
                )
        with suppress(OSError):
            cleanup_diagnostic_exports(
                diagnostics_dir=self.diagnostics_dir,
                retention_days=self.diagnostics_retention_days,
                max_exports=self.diagnostics_max_exports,
            )
        return DiagnosticsExportRead(
            filename=filename,
            path=str(target),
            event_count=len(events),
        )


def _runtime_log_summary(item: RuntimeLogInput) -> dict[str, Any]:
    try:
        payload = json.loads(item.line)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        allowed = {
            "timestamp",
            "level",
            "service",
            "component",
            "event",
            "trace_id",
            "request_id",
            "run_id",
            "operation_id",
            "span_id",
            "parent_span_id",
            "duration_ms",
            "status",
            "error_code",
            "retryable",
        }
        return {
            "bridge_service": item.service,
            "bridge_stream": item.stream,
            "event": sanitize({key: payload.get(key) for key in allowed if key in payload}),
        }
    encoded = item.line.encode("utf-8", errors="replace")
    return {
        "bridge_service": item.service,
        "bridge_stream": item.stream,
        "line_length": len(item.line),
        "line_sha256": hashlib.sha256(encoded).hexdigest(),
    }


def _parse_event(line: str) -> DiagnosticEventRead | None:
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    timestamp = payload.get("timestamp")
    event = payload.get("event") or payload.get("message")
    level = payload.get("level")
    if not isinstance(timestamp, str) or not isinstance(event, str) or not isinstance(level, str):
        return None
    context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    nested_attributes = context.get("attributes") if isinstance(context, dict) else None
    attributes: dict[str, Any] = {}
    if isinstance(nested_attributes, dict):
        attributes.update(nested_attributes)
    if isinstance(context, dict):
        for key, value in context.items():
            if key != "attributes":
                attributes[key] = value
    return DiagnosticEventRead(
        timestamp=timestamp,
        level=level,
        service=_optional_str(payload.get("service")),
        component=_optional_str(payload.get("component")),
        event=event,
        trace_id=_optional_str(payload.get("trace_id")),
        span_id=_optional_str(payload.get("span_id")),
        parent_span_id=_optional_str(payload.get("parent_span_id")),
        request_id=_optional_str(payload.get("request_id")),
        run_id=_optional_str(payload.get("run_id")),
        operation_id=_optional_str(payload.get("operation_id")),
        workspace_id=_optional_str(payload.get("workspace_id")),
        document_id=_optional_str(payload.get("document_id")),
        job_id=_optional_str(payload.get("job_id")),
        conversation_id=_optional_str(payload.get("conversation_id")),
        message_id=_optional_str(payload.get("message_id")),
        duration_ms=_optional_int(payload.get("duration_ms")),
        status=_optional_str(payload.get("status")),
        error_code=_optional_str(payload.get("error_code")),
        retryable=payload.get("retryable") if isinstance(payload.get("retryable"), bool) else None,
        metric=_optional_str(payload.get("metric")),
        attributes=attributes,
    )


def _summarize_traces(events: list[DiagnosticEventRead]) -> list[TraceSummaryRead]:
    groups: dict[str, list[DiagnosticEventRead]] = defaultdict(list)
    for event in events:
        correlation_id = event.trace_id or event.run_id or event.operation_id
        if correlation_id is not None:
            groups[correlation_id].append(event)

    traces: list[TraceSummaryRead] = []
    for correlation_id, items in groups.items():
        ordered = sorted(items, key=lambda item: item.timestamp)
        kind = _trace_kind(ordered)
        durations = [item.duration_ms for item in ordered if item.duration_ms is not None]
        status = "failed" if any(item.status == "failed" for item in ordered) else "ok"
        traces.append(
            TraceSummaryRead(
                trace_id=correlation_id,
                kind=kind,
                started_at=ordered[0].timestamp,
                latest_at=ordered[-1].timestamp,
                status=status,
                duration_ms=max(durations) if durations else None,
                event_count=len(ordered),
                events=ordered,
            )
        )
    traces.sort(key=lambda item: item.latest_at, reverse=True)
    return traces[:30]


def _trace_kind(events: list[DiagnosticEventRead]) -> str:
    preferred = ("assistant", "ingestion", "retrieval", "model_gateway", "http")
    components = {item.component for item in events if item.component is not None}
    for component in preferred:
        if component in components:
            return component
    return next(iter(components), "operation")


def _summarize_metrics(events: list[DiagnosticEventRead]) -> list[MetricSummaryRead]:
    groups: dict[str, list[DiagnosticEventRead]] = defaultdict(list)
    for event in events:
        if event.metric is not None and event.duration_ms is not None:
            groups[event.metric].append(event)
    summaries: list[MetricSummaryRead] = []
    for name, items in groups.items():
        durations = sorted(item.duration_ms for item in items if item.duration_ms is not None)
        success = sum(item.status != "failed" for item in items)
        failure = len(items) - success
        summaries.append(
            MetricSummaryRead(
                name=name,
                count=len(items),
                success=success,
                failure=failure,
                average_ms=round(sum(durations) / len(durations)) if durations else None,
                p50_ms=_percentile(durations, 0.50),
                p95_ms=_percentile(durations, 0.95),
            )
        )
    return sorted(summaries, key=lambda item: item.name)


def _percentile(values: list[int], percentile: float) -> int | None:
    if not values:
        return None
    index = max(0, min(len(values) - 1, int((len(values) - 1) * percentile + 0.5)))
    return values[index]


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None

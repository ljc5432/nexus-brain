from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class DiagnosticEventRead(BaseModel):
    timestamp: str
    level: str
    service: str | None = None
    component: str | None = None
    event: str
    trace_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    request_id: str | None = None
    run_id: str | None = None
    operation_id: str | None = None
    workspace_id: str | None = None
    document_id: str | None = None
    job_id: str | None = None
    conversation_id: str | None = None
    message_id: str | None = None
    duration_ms: int | None = None
    status: str | None = None
    error_code: str | None = None
    retryable: bool | None = None
    metric: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class TraceSummaryRead(BaseModel):
    trace_id: str
    kind: str
    started_at: str
    latest_at: str
    status: str
    duration_ms: int | None
    event_count: int
    events: list[DiagnosticEventRead]


class MetricSummaryRead(BaseModel):
    name: str
    count: int
    success: int
    failure: int
    average_ms: int | None
    p50_ms: int | None
    p95_ms: int | None


class LogRetentionRead(BaseModel):
    max_file_bytes: int
    backup_count: int
    log_retention_days: int
    diagnostics_retention_days: int
    diagnostics_max_exports: int
    cleanup_interval_seconds: int


class DiagnosticsSnapshotRead(BaseModel):
    generated_at: str
    log_directory: str
    retention: LogRetentionRead
    recent_traces: list[TraceSummaryRead]
    recent_operations: list[DiagnosticEventRead]
    recent_errors: list[DiagnosticEventRead]
    metrics: list[MetricSummaryRead]


class RuntimeLogInput(BaseModel):
    service: str
    stream: str
    line: str


class DiagnosticsExportRequest(BaseModel):
    runtime_snapshot: dict[str, Any] | None = None
    runtime_logs: list[RuntimeLogInput] = Field(default_factory=list)


class DiagnosticsExportRead(BaseModel):
    filename: str
    path: str
    event_count: int

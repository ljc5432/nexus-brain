export interface DiagnosticEvent {
  timestamp: string;
  level: string;
  service: string | null;
  component: string | null;
  event: string;
  trace_id: string | null;
  request_id: string | null;
  run_id: string | null;
  operation_id: string | null;
  workspace_id: string | null;
  document_id: string | null;
  job_id: string | null;
  conversation_id: string | null;
  message_id: string | null;
  duration_ms: number | null;
  status: string | null;
  error_code: string | null;
  retryable: boolean | null;
  metric: string | null;
  attributes: Record<string, unknown>;
}

export interface TraceSummary {
  trace_id: string;
  kind: string;
  started_at: string;
  latest_at: string;
  status: string;
  duration_ms: number | null;
  event_count: number;
  events: DiagnosticEvent[];
}

export interface MetricSummary {
  name: string;
  count: number;
  success: number;
  failure: number;
  average_ms: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
}

export interface DiagnosticsSnapshot {
  generated_at: string;
  log_directory: string;
  retention: {
    max_file_bytes: number;
    backup_count: number;
    log_retention_days: number;
    diagnostics_retention_days: number;
    diagnostics_max_exports: number;
    cleanup_interval_seconds: number;
  };
  recent_traces: TraceSummary[];
  recent_operations: DiagnosticEvent[];
  recent_errors: DiagnosticEvent[];
  metrics: MetricSummary[];
}

export interface DiagnosticsExport {
  filename: string;
  path: string;
  event_count: number;
}

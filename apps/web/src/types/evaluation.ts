export type EvalSubject = "retrieval" | "citation" | "research" | "action" | "safety" | "reliability";
export type EvalCaseStatus = "passed" | "failed" | "error" | "skipped";
export type EvalRunStatus = "pending" | "running" | "completed" | "completed_with_errors" | "failed";
export type GateStatus = "pass" | "warn" | "fail";

export interface EvalDatasetSummary {
  dataset_id: string;
  version: string;
  name: string;
  description: string;
  case_count: number;
  subjects: EvalSubject[];
  fingerprint: string;
}

export interface EvalRun {
  id: string;
  dataset_id: string;
  dataset_version: string;
  label: string | null;
  baseline_run_id: string | null;
  status: EvalRunStatus;
  subject_fingerprint: string;
  gate_status: GateStatus | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface EvalCaseResult {
  id: string;
  case_id: string;
  subject: EvalSubject;
  adapter: string;
  status: EvalCaseStatus;
  source_run_id: string | null;
  output: Record<string, unknown>;
  violations: string[];
  duration_ms: number;
  error_code: string | null;
  created_at: string;
}

export interface EvalMetricResult {
  metric_key: string;
  value: number;
  aggregation: "mean" | "sum" | "min" | "max" | "last";
  sample_count: number;
  scope: string;
}

export interface GateRuleResult {
  metric_key: string;
  observed: number | null;
  operator: "gte" | "gt" | "lte" | "lt" | "eq";
  threshold: number;
  hard_gate: boolean;
  passed: boolean | null;
  message: string;
}

export interface ReleaseGateDecision {
  policy_id: string;
  status: GateStatus;
  strict: boolean;
  rules: GateRuleResult[];
  violations: string[];
  warnings: string[];
}

export interface EvalRunDetail {
  run: EvalRun;
  subject_snapshot: Record<string, unknown>;
  cases: EvalCaseResult[];
  metrics: EvalMetricResult[];
  gate: ReleaseGateDecision | null;
}

export interface MetricComparison {
  metric_key: string;
  baseline: number | null;
  candidate: number | null;
  delta: number | null;
}

export interface EvalComparison {
  baseline_run_id: string;
  candidate_run_id: string;
  metrics: MetricComparison[];
  created_at: string;
}

export interface EvalCaseDefinition {
  case_id: string;
  subject: EvalSubject;
  adapter: string;
  input: Record<string, unknown>;
  expected: Record<string, unknown>;
  tags: string[];
  metric_config?: Record<string, unknown>;
}

export interface FeedbackCandidate {
  id: string;
  workspace_id: string;
  source_type: "assistant" | "research" | "action" | "evaluation";
  source_run_id: string;
  rating: "up" | "down";
  reason: string;
  status: "pending" | "confirmed" | "rejected";
  proposed_case: EvalCaseDefinition | null;
  confirmed_case: EvalCaseDefinition | null;
  reviewer_note: string | null;
  created_at: string;
  updated_at: string;
  reviewed_at: string | null;
}

export interface EvalCaseBinding {
  source_run_id?: string | null;
  payload?: Record<string, unknown>;
}

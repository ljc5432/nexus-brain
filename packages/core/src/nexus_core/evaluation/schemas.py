from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

EvalSubject = Literal["retrieval", "citation", "research", "action", "safety", "reliability"]
EvalCaseStatus = Literal["passed", "failed", "error", "skipped"]
EvalRunStatus = Literal["pending", "running", "completed", "completed_with_errors", "failed"]
MetricAggregation = Literal["mean", "sum", "min", "max", "last"]
GateStatus = Literal["pass", "warn", "fail"]
GateOperator = Literal["gte", "gt", "lte", "lt", "eq"]


class EvalCaseDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=120)
    subject: EvalSubject
    adapter: str = Field(min_length=1, max_length=80)
    input: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list, max_length=32)
    metric_config: dict[str, Any] = Field(default_factory=dict)


class EvalDatasetDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["nexus-eval-dataset-v1"] = "nexus-eval-dataset-v1"
    dataset_id: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    cases: list[EvalCaseDefinition] = Field(min_length=1, max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def case_ids_are_unique(self) -> EvalDatasetDefinition:
        ids = [case.case_id for case in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("evaluation dataset case_id values must be unique")
        return self


class EvalCaseBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_run_id: str | None = Field(default=None, max_length=36)
    payload: dict[str, Any] = Field(default_factory=dict)


class MetricObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=120)
    value: float
    aggregation: MetricAggregation = "mean"
    metadata: dict[str, Any] = Field(default_factory=dict)


class AdapterExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    metrics: list[MetricObservation] = Field(default_factory=list)
    output: dict[str, Any] = Field(default_factory=dict)
    violations: list[str] = Field(default_factory=list)


class EvalSubjectSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_version: Literal["eval-subject-snapshot-v1"] = "eval-subject-snapshot-v1"
    schema_revision: str | None = None
    app_stage: str = "S10"
    code_revision: str = "unknown"
    generation_model_id: str | None = None
    embedding_model_id: str | None = None
    dataset_id: str
    dataset_version: str
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)


class EvalCaseExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    status: EvalCaseStatus
    subject: EvalSubject
    adapter: str
    source_run_id: str | None = None
    passed: bool
    metrics: list[MetricObservation] = Field(default_factory=list)
    output: dict[str, Any] = Field(default_factory=dict)
    violations: list[str] = Field(default_factory=list)
    duration_ms: int = Field(ge=0)
    error_code: str | None = None


class AggregateMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    value: float
    aggregation: MetricAggregation
    sample_count: int = Field(ge=1)


class GateMetricRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_key: str
    operator: GateOperator
    threshold: float
    hard_gate: bool = False
    description: str = ""


class ReleaseGatePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: str
    version: str
    rules: list[GateMetricRule] = Field(min_length=1)


class GateRuleResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_key: str
    observed: float | None = None
    operator: GateOperator
    threshold: float
    hard_gate: bool
    passed: bool | None = None
    message: str


class ReleaseGateDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: str
    status: GateStatus
    strict: bool
    rules: list[GateRuleResult]
    violations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class EvalRunResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    dataset_id: str
    dataset_version: str
    status: EvalRunStatus
    subject_fingerprint: str
    cases: list[EvalCaseExecution]
    metrics: list[AggregateMetric]
    gate: ReleaseGateDecision


class MetricComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_key: str
    baseline: float | None
    candidate: float | None
    delta: float | None


class EvalComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_run_id: str
    candidate_run_id: str
    metrics: list[MetricComparison]
    created_at: datetime


FeedbackSourceType = Literal["assistant", "research", "action", "evaluation"]
FeedbackRating = Literal["up", "down"]
FeedbackStatus = Literal["pending", "confirmed", "rejected"]
FeedbackReviewDecision = Literal["confirm", "reject"]


class EvalDatasetSummaryRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    version: str
    name: str
    description: str
    case_count: int = Field(ge=1)
    subjects: list[EvalSubject]
    fingerprint: str = Field(min_length=64, max_length=64)


class EvalRunRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    dataset_id: str
    dataset_version: str
    label: str | None
    baseline_run_id: str | None
    status: EvalRunStatus
    subject_fingerprint: str
    gate_status: GateStatus | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class EvalCaseResultRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    case_id: str
    subject: EvalSubject
    adapter: str
    status: EvalCaseStatus
    source_run_id: str | None
    output: dict[str, Any]
    violations: list[str]
    duration_ms: int
    error_code: str | None
    created_at: datetime


class EvalMetricResultRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_key: str
    value: float
    aggregation: MetricAggregation
    sample_count: int
    scope: str


class EvalRunDetailRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run: EvalRunRead
    subject_snapshot: dict[str, Any]
    cases: list[EvalCaseResultRead]
    metrics: list[EvalMetricResultRead]
    gate: ReleaseGateDecision | None


class EvalRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1, max_length=120)
    version: str | None = Field(default=None, max_length=80)
    label: str | None = Field(default=None, max_length=120)
    baseline_run_id: str | None = Field(default=None, max_length=36)
    code_revision: str = Field(default="unknown", max_length=120)
    strict_gate: bool = False
    bindings: dict[str, EvalCaseBinding] = Field(default_factory=dict)
    snapshot_config: dict[str, Any] = Field(default_factory=dict)


class EvalCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_run_id: str = Field(min_length=1, max_length=36)
    candidate_run_id: str = Field(min_length=1, max_length=36)


class FeedbackCandidateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(min_length=1, max_length=36)
    source_type: FeedbackSourceType
    source_run_id: str = Field(min_length=1, max_length=36)
    rating: FeedbackRating
    reason: str = Field(min_length=1, max_length=4000)
    proposed_case: EvalCaseDefinition | None = None


class FeedbackCandidateReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: FeedbackReviewDecision
    reviewer_note: str | None = Field(default=None, max_length=4000)
    confirmed_case: EvalCaseDefinition | None = None

    @model_validator(mode="after")
    def confirmed_case_required(self) -> FeedbackCandidateReview:
        if self.decision == "confirm" and self.confirmed_case is None:
            raise ValueError("confirmed_case is required when confirming feedback")
        if self.decision == "reject" and self.confirmed_case is not None:
            raise ValueError("confirmed_case must be omitted when rejecting feedback")
        return self


class FeedbackCandidateRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    workspace_id: str
    source_type: FeedbackSourceType
    source_run_id: str
    rating: FeedbackRating
    reason: str
    status: FeedbackStatus
    proposed_case: EvalCaseDefinition | None
    confirmed_case: EvalCaseDefinition | None
    reviewer_note: str | None
    created_at: datetime
    updated_at: datetime
    reviewed_at: datetime | None

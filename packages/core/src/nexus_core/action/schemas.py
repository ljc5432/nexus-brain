from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolRisk(StrEnum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    EXTERNAL = "external"


class ToolPolicyDecision(StrEnum):
    ALLOW = "allow"
    APPROVAL_REQUIRED = "approval_required"
    DENY = "deny"


class ToolIdempotencyMode(StrEnum):
    READ_ONLY = "read_only"
    KEYED = "keyed"
    NONE = "none"


class ToolDescriptorRead(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source: Literal["builtin", "mcp"] = "builtin"
    provider: str | None = Field(default=None, max_length=160)
    description: str = Field(min_length=1, max_length=1000)
    risk: ToolRisk
    permissions: list[str]
    timeout_seconds: int = Field(ge=1, le=600)
    idempotency: ToolIdempotencyMode
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]


class PolicyEvaluation(BaseModel):
    decision: ToolPolicyDecision
    reason: str = Field(min_length=1, max_length=1000)
    risk: ToolRisk
    matched_rule: str = Field(min_length=1, max_length=160)
    missing_permissions: list[str] = Field(default_factory=list)


class WorkspaceDocumentSummary(BaseModel):
    document_id: str
    title: str
    media_type: str
    status: str
    chunk_count: int = Field(ge=0)
    created_at: datetime


class WorkspaceListInput(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)


class WorkspaceListOutput(BaseModel):
    workspace_id: str
    documents: list[WorkspaceDocumentSummary]


class WorkspaceReadInput(BaseModel):
    document_id: str = Field(min_length=1, max_length=36)
    chunk_index: int | None = Field(default=None, ge=0)
    max_chars: int = Field(default=12_000, ge=200, le=60_000)


class WorkspaceReadChunk(BaseModel):
    chunk_id: str
    chunk_index: int = Field(ge=0)
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkspaceReadOutput(BaseModel):
    workspace_id: str
    document_id: str
    title: str
    chunks: list[WorkspaceReadChunk]
    total_chars: int = Field(ge=0)
    truncated: bool


class WorkspaceSearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=20)


class WorkspaceSearchHit(BaseModel):
    chunk_id: str
    document_id: str
    chunk_index: int = Field(ge=0)
    text: str
    final_rank: int = Field(ge=1)
    dense_score: float | None = None
    lexical_score: float | None = None
    fusion_score: float | None = None


class WorkspaceSearchOutput(BaseModel):
    workspace_id: str
    query: str
    hits: list[WorkspaceSearchHit]
    warnings: list[str] = Field(default_factory=list)


class ArtifactCreateInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    relative_path: str = Field(min_length=1, max_length=700)
    content: str = Field(default="", max_length=1_000_000)
    media_type: str = Field(default="text/markdown", max_length=120)


class ArtifactWriteInput(BaseModel):
    artifact_id: str = Field(min_length=1, max_length=36)
    content: str = Field(max_length=1_000_000)


class ArtifactOutput(BaseModel):
    artifact_id: str
    workspace_id: str
    title: str
    relative_path: str
    media_type: str
    version: int = Field(ge=1)
    content_hash: str = Field(min_length=64, max_length=64)
    byte_size: int = Field(ge=0)
    updated_at: datetime


class TaskCreateInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=8000)
    due_at: datetime | None = None


class TaskUpdateInput(BaseModel):
    task_id: str = Field(min_length=1, max_length=36)
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=8000)
    status: str | None = Field(default=None, pattern="^(todo|in_progress|done|cancelled)$")
    due_at: datetime | None = None


class TaskOutput(BaseModel):
    task_id: str
    workspace_id: str
    title: str
    description: str | None
    status: str
    due_at: datetime | None
    created_at: datetime
    updated_at: datetime


ActionRunStatus = Literal[
    "pending", "running", "waiting_approval", "completed", "failed", "cancelled"
]
ActionStepStatus = Literal[
    "pending", "running", "waiting_approval", "completed", "failed", "cancelled"
]
ToolCallStatus = Literal[
    "pending",
    "waiting_approval",
    "running",
    "completed",
    "failed",
    "cancelled",
    "rejected",
    "denied",
]
ApprovalStatus = Literal["pending", "resolved"]
ApprovalDecision = Literal["approve", "reject", "edit"]


class ActionPlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: str = Field(min_length=1, max_length=500)
    tool_name: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any]
    reason: str = Field(min_length=1, max_length=1000)
    success_criteria: str = Field(min_length=1, max_length=1000)


class ActionPlanOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=1500)
    steps: list[ActionPlanStep] = Field(min_length=1, max_length=8)


class PersistedActionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=0, le=1)
    plan: ActionPlanOutput
    replan_reason: str | None = Field(default=None, max_length=1500)


class ActionRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(min_length=1, max_length=36)
    goal: str = Field(min_length=3, max_length=8000)
    generation_model_id: str | None = Field(default=None, max_length=36)


class ActionRunRead(BaseModel):
    id: str
    workspace_id: str
    goal: str
    status: ActionRunStatus
    current_step: str | None
    generation_model_id: str | None
    plan: PersistedActionPlan | None
    cancel_requested: bool
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None


class ActionStepRead(BaseModel):
    id: str
    run_id: str
    step_key: str
    status: ActionStepStatus
    attempt_no: int
    started_at: datetime | None
    completed_at: datetime | None
    error_code: str | None
    metadata: dict[str, Any] | None


class ToolCallRead(BaseModel):
    id: str
    run_id: str
    step_id: str | None
    workspace_id: str
    tool_name: str
    risk: ToolRisk
    arguments: dict[str, Any]
    args_hash: str
    idempotency_key: str
    status: ToolCallStatus
    attempt_no: int
    policy_decision: ToolPolicyDecision | None
    policy_reason: str | None
    result: dict[str, Any] | None
    result_ref: str | None
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime


class ActionApprovalRead(BaseModel):
    id: str
    run_id: str
    tool_call_id: str
    workspace_id: str
    status: ApprovalStatus
    decision: ApprovalDecision | None
    risk: ToolRisk
    reason: str
    affected_resource: str | None
    requested_arguments: dict[str, Any]
    resolved_arguments: dict[str, Any] | None
    requested_at: datetime
    decided_at: datetime | None


class ApprovalResolveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ApprovalDecision
    arguments: dict[str, Any] | None = None


class ActionRunDetailRead(BaseModel):
    run: ActionRunRead
    steps: list[ActionStepRead]
    tool_calls: list[ToolCallRead]
    approvals: list[ActionApprovalRead]

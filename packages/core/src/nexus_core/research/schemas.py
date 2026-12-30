from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nexus_core.research.budget import ResearchBudgetLimits

MAX_RESEARCH_SUB_QUESTIONS = 8
MAX_RESEARCH_CLAIMS = 10
MAX_RESEARCH_FINDINGS = 8
MAX_RESEARCH_FINDING_SYNTHESIS_CHARS = 3000
MAX_RESEARCH_FINDING_CLAIMS = 6

ResearchRunStatus = Literal[
    "pending",
    "running",
    "paused",
    "completed",
    "failed",
    "cancelled",
]
ResearchStepStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
ResearchSubQuestionStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
ResearchClaimClassification = Literal[
    "evidence_backed",
    "inference",
    "insufficient_evidence",
]
ResearchEvidenceRelation = Literal["support", "conflict"]


class ResearchRunCreate(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=36)
    conversation_id: str = Field(min_length=1, max_length=36)
    query: str = Field(min_length=2, max_length=20_000)
    generation_model_id: str | None = Field(default=None, max_length=36)
    contract_version: Literal[1, 2] = 1
    document_ids: list[str] | None = Field(default=None, max_length=200)
    budget: ResearchBudgetLimits | None = None

    @model_validator(mode="after")
    def require_bounded_contract(self) -> ResearchRunCreate:
        if self.budget is not None and self.contract_version < 2:
            raise ValueError("Research budget limits require contract_version=2")
        return self


class ResearchRunRead(BaseModel):
    contract_version: int = 1
    evidence_revision: int = 0
    ledger_revision: int | None = None
    assessment_json: str | None = None
    repair_round: int = 0
    retrieval_query_count: int = 0
    supplemental_query_count: int = 0
    quality_status: str = "not_assessed"
    stop_reason: str | None = None
    budget_state_json: str | None = None
    id: str
    workspace_id: str
    conversation_id: str
    query: str
    status: ResearchRunStatus
    current_step: str | None
    pause_requested: bool
    cancel_requested: bool
    generation_model_id: str | None
    scope_json: str | None
    planning_completed_at: datetime | None
    evidence_completed_at: datetime | None
    ledger_completed_at: datetime | None
    report_requested: bool
    synthesis_completed_at: datetime | None
    report_completed_at: datetime | None
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None


class ResearchStepRead(BaseModel):
    id: str
    run_id: str
    step_key: str
    status: ResearchStepStatus
    attempt_no: int = Field(ge=1)
    started_at: datetime | None
    completed_at: datetime | None
    error_code: str | None
    metadata_json: str | None


class ResearchScopeOutput(BaseModel):
    """Strict structured output for the S8 scope node."""

    model_config = ConfigDict(extra="forbid")

    goal: str = Field(min_length=1, max_length=4000)
    constraints: list[str] = Field(default_factory=list, max_length=12)
    success_criteria: list[str] = Field(min_length=1, max_length=12)
    given_facts: list[str] = Field(default_factory=list, max_length=12)
    assumptions: list[str] = Field(default_factory=list, max_length=12)
    unknowns: list[str] = Field(default_factory=list, max_length=12)

    @property
    def criteria(self) -> list[dict[str, str]]:
        return [
            {"criterion_id": f"C{index:02}", "required_deliverable": value}
            for index, value in enumerate(self.success_criteria, start=1)
        ]


class ResearchSubQuestionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=2, max_length=4000)
    purpose: str = Field(min_length=1, max_length=2000)
    retrieval_query: str = Field(min_length=2, max_length=2000)
    criterion_ids: list[str] = Field(default_factory=list, max_length=12)
    expected_output: str = Field(default="", max_length=2000)


class ResearchDecompositionOutput(BaseModel):
    """Strict one-level decomposition contract; recursive decomposition is intentionally absent."""

    model_config = ConfigDict(extra="forbid")

    sub_questions: list[ResearchSubQuestionDraft] = Field(
        min_length=1,
        max_length=MAX_RESEARCH_SUB_QUESTIONS,
    )

    @model_validator(mode="after")
    def require_unique_questions(self) -> ResearchDecompositionOutput:
        normalized = [" ".join(item.question.casefold().split()) for item in self.sub_questions]
        if len(normalized) != len(set(normalized)):
            raise ValueError("research sub-questions must be unique")
        retrieval_queries = [
            " ".join(item.retrieval_query.casefold().split()) for item in self.sub_questions
        ]
        if len(retrieval_queries) != len(set(retrieval_queries)):
            raise ValueError("research retrieval queries must be unique")
        return self


class ResearchCalculationDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expression: str = Field(min_length=1, max_length=200)
    expected_value: str = Field(min_length=1, max_length=100)
    unit: str = Field(default="", max_length=100)


class ResearchLedgerClaimDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str = Field(min_length=2, max_length=4000)
    classification: ResearchClaimClassification
    supporting_evidence_ids: list[str] = Field(default_factory=list, max_length=12)
    conflicting_evidence_ids: list[str] = Field(default_factory=list, max_length=12)
    calculations: list[ResearchCalculationDraft] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_evidence_relations(self) -> ResearchLedgerClaimDraft:
        support = list(dict.fromkeys(self.supporting_evidence_ids))
        conflict = list(dict.fromkeys(self.conflicting_evidence_ids))
        if len(support) != len(self.supporting_evidence_ids):
            raise ValueError("supporting evidence IDs must be unique")
        if len(conflict) != len(self.conflicting_evidence_ids):
            raise ValueError("conflicting evidence IDs must be unique")
        if set(support) & set(conflict):
            raise ValueError("the same evidence cannot both support and conflict with a claim")
        if self.classification == "evidence_backed" and not support:
            raise ValueError("evidence-backed claims require supporting evidence")
        return self


class ResearchLedgerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[ResearchLedgerClaimDraft] = Field(
        min_length=1,
        max_length=MAX_RESEARCH_CLAIMS,
    )

    @model_validator(mode="after")
    def require_unique_claims(self) -> ResearchLedgerOutput:
        normalized = [" ".join(item.claim.casefold().split()) for item in self.claims]
        if len(normalized) != len(set(normalized)):
            raise ValueError("research ledger claims must be unique")
        return self


class ResearchReportFindingDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=240)
    synthesis: str = Field(min_length=2, max_length=MAX_RESEARCH_FINDING_SYNTHESIS_CHARS)
    claim_ids: list[str] = Field(min_length=1, max_length=MAX_RESEARCH_FINDING_CLAIMS)

    @model_validator(mode="after")
    def require_unique_claim_ids(self) -> ResearchReportFindingDraft:
        if len(self.claim_ids) != len(set(self.claim_ids)):
            raise ValueError("finding claim IDs must be unique")
        return self


class ResearchReportDraftOutput(BaseModel):
    """Structured synthesis contract; citations are attached deterministically afterwards."""

    model_config = ConfigDict(extra="forbid")

    executive_summary: str = Field(min_length=2, max_length=4000)
    executive_summary_claim_ids: list[str] = Field(min_length=1, max_length=MAX_RESEARCH_CLAIMS)
    findings: list[ResearchReportFindingDraft] = Field(
        min_length=0,
        max_length=MAX_RESEARCH_FINDINGS,
    )
    conflicts_uncertainty: str = Field(min_length=2, max_length=4000)
    conflicts_uncertainty_claim_ids: list[str] = Field(
        default_factory=list,
        max_length=MAX_RESEARCH_CLAIMS,
    )
    conclusion: str = Field(min_length=2, max_length=3000)
    conclusion_claim_ids: list[str] = Field(min_length=1, max_length=MAX_RESEARCH_CLAIMS)

    @model_validator(mode="after")
    def require_unique_section_claim_ids(self) -> ResearchReportDraftOutput:
        groups = [
            self.executive_summary_claim_ids,
            self.conflicts_uncertainty_claim_ids,
            self.conclusion_claim_ids,
        ]
        if any(len(group) != len(set(group)) for group in groups):
            raise ValueError("report section claim IDs must be unique within each section")
        return self


class ResearchSubQuestionRead(BaseModel):
    criterion_ids_json: str = "[]"
    outcome_status: str = "pending"
    task_result_json: str | None = None
    query_history_json: str = "[]"
    id: str
    run_id: str
    ordinal: int = Field(ge=1, le=MAX_RESEARCH_SUB_QUESTIONS)
    question: str
    purpose: str | None
    retrieval_query: str | None
    status: ResearchSubQuestionStatus
    retrieval_trace_json: str | None
    created_at: datetime
    updated_at: datetime


class ResearchEvidenceRead(BaseModel):
    id: str
    run_id: str
    workspace_id: str
    document_id: str
    document_title_snapshot: str
    chunk_id: str
    chunk_index: int = Field(ge=0)
    page: int | None = Field(default=None, ge=1)
    element_id: str | None
    parent_key: str | None
    excerpt: str
    normalized_fingerprint: str = Field(min_length=64, max_length=64)
    source_metadata_json: str | None
    created_at: datetime


class ResearchEvidenceLinkRead(BaseModel):
    id: str
    sub_question_id: str
    evidence_id: str
    final_rank: int | None = Field(default=None, ge=1)
    dense_score: float | None
    lexical_score: float | None
    fusion_score: float | None
    rerank_score: float | None


class ResearchClaimEvidenceRead(BaseModel):
    evidence_id: str
    relation: ResearchEvidenceRelation


class ResearchClaimRead(BaseModel):
    id: str
    run_id: str
    ordinal: int = Field(ge=1)
    claim: str
    classification: ResearchClaimClassification
    evidence: list[ResearchClaimEvidenceRead] = Field(default_factory=list)
    created_at: datetime

    @model_validator(mode="after")
    def evidence_backed_claim_requires_support(self) -> ResearchClaimRead:
        if self.classification == "evidence_backed" and not any(
            item.relation == "support" for item in self.evidence
        ):
            raise ValueError("evidence-backed claims require supporting evidence")
        return self


class ResearchReportRead(BaseModel):
    evidence_revision: int = 0
    semantic_review_json: str | None = None
    id: str
    run_id: str
    executive_summary: str
    findings_json: str
    conflicts_uncertainty: str
    conclusion: str
    report_markdown: str
    citation_validation_json: str | None
    created_at: datetime
    updated_at: datetime


class ResearchRunList(BaseModel):
    items: list[ResearchRunRead] = Field(default_factory=list)


class ResearchRunDetailRead(BaseModel):
    run: ResearchRunRead
    steps: list[ResearchStepRead] = Field(default_factory=list)
    sub_questions: list[ResearchSubQuestionRead] = Field(default_factory=list)
    evidence: list[ResearchEvidenceRead] = Field(default_factory=list)
    evidence_links: list[ResearchEvidenceLinkRead] = Field(default_factory=list)
    claims: list[ResearchClaimRead] = Field(default_factory=list)
    report: ResearchReportRead | None = None


class ResearchCriterionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion_id: str
    status: Literal["sufficient", "partial", "insufficient", "conflicted"]
    claim_ids: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(min_length=1, max_length=2000)


class ResearchSupportAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_id: str
    status: Literal["supported", "contradicted", "insufficient"]
    evidence_id: str | None = None
    supporting_quote: str = Field(default="", max_length=4000)
    reason: str = Field(min_length=1, max_length=2000)


class ResearchGapQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sub_question_id: str
    criterion_id: str
    query: str = Field(min_length=2, max_length=2000)


class ResearchAssessmentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criteria: list[ResearchCriterionAssessment] = Field(default_factory=list, max_length=12)
    support_checks: list[ResearchSupportAssessment] = Field(default_factory=list, max_length=10)
    gap_queries: list[ResearchGapQuery] = Field(default_factory=list, max_length=2)


class ResearchReportReviewOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["supported", "unsupported", "uncertain"]
    issues: list[str] = Field(default_factory=list, max_length=12)
    revised_report: ResearchReportDraftOutput | None = None

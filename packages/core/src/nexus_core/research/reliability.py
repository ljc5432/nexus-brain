from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.research.repository import (
    ResearchClaimRepository,
    ResearchEvidenceRepository,
    ResearchReportRepository,
    ResearchSubQuestionRepository,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentModel,
    ResearchRunModel,
    ResearchStepModel,
)

_REQUIRED_REPORT_SECTIONS = (
    "# Research Report",
    "## Executive Summary",
    "## Findings",
    "## Evidence",
    "## Conflicts / Uncertainty",
    "## Conclusion",
    "## Sources",
)


class GoldenResearchExpectation(BaseModel):
    """Deterministic acceptance contract for one persisted ResearchGraph run."""

    case_id: str = Field(min_length=1, max_length=120)
    expected_status: str = "completed"
    expected_current_step: str = "report.ready"
    min_claim_count: int = Field(default=1, ge=0)
    max_claim_count: int = Field(default=10, ge=1)
    min_source_count: int = Field(default=1, ge=0)
    require_citation_validation: bool = True
    require_all_sources_in_run_workspace: bool = True
    require_all_claim_evidence_in_run: bool = True
    required_claim_terms: list[str] = Field(default_factory=list)
    forbidden_claim_terms: list[str] = Field(default_factory=list)
    required_report_terms: list[str] = Field(default_factory=list)
    forbidden_report_terms: list[str] = Field(default_factory=list)
    required_classifications: list[str] = Field(default_factory=list)
    forbidden_classifications: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ResearchIntegrityReport:
    run_id: str
    passed: bool
    violations: tuple[str, ...]
    claim_count: int
    evidence_count: int
    source_count: int
    completed_step_count: int


@dataclass(frozen=True, slots=True)
class GoldenResearchEvaluation:
    case_id: str
    run_id: str
    passed: bool
    violations: tuple[str, ...]


class ResearchReliabilityInspector:
    """Inspect persisted ResearchGraph artifacts without calling any model or retrieval service."""

    def __init__(self, *, storage: StorageRuntime) -> None:
        self.storage = storage

    def inspect(self, run_id: str) -> ResearchIntegrityReport:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run does not exist.",
                    status_code=404,
                )
            violations: list[str] = []
            evidence = ResearchEvidenceRepository(session).list_for_run(run_id)
            claims = ResearchClaimRepository(session).list_for_run(run_id)
            report = ResearchReportRepository(session).get_for_run(run_id)
            questions = ResearchSubQuestionRepository(session).list_for_run(run_id)
            steps = list(
                session.query(ResearchStepModel).filter(ResearchStepModel.run_id == run_id).all()
            )

            self._check_stage_timestamps(run, violations)
            self._check_child_statuses(run, questions, steps, violations)
            self._check_evidence_scope(session, run, evidence, violations)
            self._check_claim_relations(session, run_id, claims, evidence, violations)
            source_count = self._check_report(run, report, evidence, violations)

            return ResearchIntegrityReport(
                run_id=run_id,
                passed=not violations,
                violations=tuple(violations),
                claim_count=len(claims),
                evidence_count=len(evidence),
                source_count=source_count,
                completed_step_count=sum(step.status == "completed" for step in steps),
            )

    @staticmethod
    def _check_stage_timestamps(run: ResearchRunModel, violations: list[str]) -> None:
        ordered = [
            ("planning_completed_at", run.planning_completed_at),
            ("evidence_completed_at", run.evidence_completed_at),
            ("ledger_completed_at", run.ledger_completed_at),
        ]
        if run.report_requested:
            ordered.extend(
                [
                    ("synthesis_completed_at", run.synthesis_completed_at),
                    ("report_completed_at", run.report_completed_at),
                ]
            )
        previous_name: str | None = None
        previous_value: Any | None = None
        for name, value in ordered:
            if value is None:
                continue
            if previous_value is not None and value < previous_value:
                violations.append(f"stage timestamp order invalid: {previous_name}>{name}")
            previous_name = name
            previous_value = value

        if run.status == "completed":
            if run.completed_at is None:
                violations.append("completed run has no completed_at")
            if run.report_requested and run.report_completed_at is None:
                violations.append("completed report-requested run has no report_completed_at")
            if run.current_step != "report.ready" and run.report_requested:
                violations.append("completed report-requested run is not at report.ready")

        if run.cancel_requested and run.status in {"completed", "failed"}:
            violations.append("cancel-requested run has non-cancelled terminal status")
        if run.status == "cancelled":
            if not run.cancel_requested:
                violations.append("cancelled run has no cancel request")
            if run.completed_at is None:
                violations.append("cancelled run has no completed_at")
            if run.current_step != "cancelled":
                violations.append("cancelled run is not at cancelled current_step")
            if run.error_code is not None:
                violations.append("cancelled run retains terminal error_code")
            if run.lock_owner is not None:
                violations.append("cancelled run still owns a worker lock")

    @staticmethod
    def _check_child_statuses(
        run: ResearchRunModel,
        questions: list[Any],
        steps: list[ResearchStepModel],
        violations: list[str],
    ) -> None:
        if run.status == "cancelled":
            if any(question.status in {"pending", "running"} for question in questions):
                violations.append("cancelled run retains unfinished sub-questions")
            if any(step.status in {"pending", "running"} for step in steps):
                violations.append("cancelled run retains unfinished steps")
        if run.status == "paused" and run.lock_owner is not None:
            violations.append("paused run still owns a worker lock")

    @staticmethod
    def _check_evidence_scope(
        session: Session,
        run: ResearchRunModel,
        evidence: list[Any],
        violations: list[str],
    ) -> None:
        for item in evidence:
            if item.run_id != run.id:
                violations.append(f"evidence outside run: {item.id}")
            if item.workspace_id != run.workspace_id:
                violations.append(f"evidence workspace leak: {item.id}")
            document = session.get(DocumentModel, item.document_id)
            chunk = session.get(DocumentChunkModel, item.chunk_id)
            if document is None:
                violations.append(f"evidence document missing: {item.id}")
                continue
            if chunk is None:
                violations.append(f"evidence chunk missing: {item.id}")
                continue
            if document.workspace_id != run.workspace_id:
                violations.append(f"document workspace leak: {document.id}")
            if chunk.workspace_id != run.workspace_id:
                violations.append(f"chunk workspace leak: {chunk.id}")
            if chunk.document_id != item.document_id:
                violations.append(f"evidence chunk/document mismatch: {item.id}")
            if document.archived_at is not None or document.status != "ready":
                violations.append(f"evidence document is not citation-ready: {document.id}")

    @staticmethod
    def _check_claim_relations(
        session: Session,
        run_id: str,
        claims: list[Any],
        evidence: list[Any],
        violations: list[str],
    ) -> None:
        claim_ids = {claim.id for claim in claims}
        evidence_ids = {item.id for item in evidence}
        relations = ResearchClaimRepository(session).evidence_for_claims(list(claim_ids))
        for relation in relations:
            if relation.claim_id not in claim_ids:
                violations.append(f"claim relation outside run: {relation.claim_id}")
            if relation.evidence_id not in evidence_ids:
                violations.append(f"claim evidence outside run: {relation.evidence_id}")

    @staticmethod
    def _check_report(
        run: ResearchRunModel,
        report: Any | None,
        evidence: list[Any],
        violations: list[str],
    ) -> int:
        if report is None:
            if run.report_completed_at is not None or run.status == "completed":
                violations.append("completed run is missing research report")
            return 0
        if report.run_id != run.id:
            violations.append("report does not belong to run")
        if report.report_markdown:
            for section in _REQUIRED_REPORT_SECTIONS:
                if section not in report.report_markdown:
                    violations.append(f"report section missing: {section}")
        if report.citation_validation_json is None:
            if run.report_completed_at is not None:
                violations.append("completed report has no citation validation payload")
            return 0
        try:
            payload = json.loads(report.citation_validation_json)
        except json.JSONDecodeError:
            violations.append("citation validation payload is invalid JSON")
            return 0
        if not isinstance(payload, dict):
            violations.append("citation validation payload is not an object")
            return 0
        if payload.get("status") != "passed":
            violations.append("citation validation status is not passed")
        if payload.get("validator") != "workspace-citation-v1":
            violations.append("unexpected citation validator")
        sources = payload.get("sources", [])
        if not isinstance(sources, list):
            violations.append("citation sources payload is not a list")
            return 0
        evidence_by_id = {item.id: item for item in evidence}
        for source in sources:
            if not isinstance(source, dict):
                violations.append("citation source entry is not an object")
                continue
            evidence_id = source.get("evidence_id")
            item = evidence_by_id.get(evidence_id)
            if item is None:
                violations.append(f"citation evidence outside run: {evidence_id}")
                continue
            if item.workspace_id != run.workspace_id:
                violations.append(f"citation workspace leak: {evidence_id}")
            if "memory_id" in source or "thread_summary_id" in source:
                violations.append("memory/thread summary appeared in citation provenance")
        return len(sources)


class GoldenResearchEvaluator:
    """Apply deterministic golden expectations to an already-persisted ResearchGraph run."""

    def __init__(self, *, storage: StorageRuntime) -> None:
        self.storage = storage
        self.inspector = ResearchReliabilityInspector(storage=storage)

    def evaluate(
        self,
        run_id: str,
        expectation: GoldenResearchExpectation,
    ) -> GoldenResearchEvaluation:
        integrity = self.inspector.inspect(run_id)
        violations = list(integrity.violations)
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run does not exist.",
                    status_code=404,
                )
            claims = ResearchClaimRepository(session).list_for_run(run_id)
            report = ResearchReportRepository(session).get_for_run(run_id)
            claim_text = "\n".join(claim.claim for claim in claims).casefold()
            classifications = {claim.classification for claim in claims}
            report_text = "" if report is None else report.report_markdown.casefold()

            if run.status != expectation.expected_status:
                violations.append(
                    f"status mismatch: expected={expectation.expected_status} actual={run.status}"
                )
            if run.current_step != expectation.expected_current_step:
                violations.append(
                    "current step mismatch: "
                    f"expected={expectation.expected_current_step} actual={run.current_step}"
                )
            if not expectation.min_claim_count <= len(claims) <= expectation.max_claim_count:
                violations.append(
                    "claim count out of bounds: "
                    f"{len(claims)} not in "
                    f"[{expectation.min_claim_count},{expectation.max_claim_count}]"
                )
            if integrity.source_count < expectation.min_source_count:
                violations.append(f"source count below minimum: {integrity.source_count}")
            for term in expectation.required_claim_terms:
                if term.casefold() not in claim_text:
                    violations.append(f"required claim term missing: {term}")
            for term in expectation.forbidden_claim_terms:
                if term.casefold() in claim_text:
                    violations.append(f"forbidden claim term present: {term}")
            for term in expectation.required_report_terms:
                if term.casefold() not in report_text:
                    violations.append(f"required report term missing: {term}")
            for term in expectation.forbidden_report_terms:
                if term.casefold() in report_text:
                    violations.append(f"forbidden report term present: {term}")
            for classification in expectation.required_classifications:
                if classification not in classifications:
                    violations.append(f"required classification missing: {classification}")
            for classification in expectation.forbidden_classifications:
                if classification in classifications:
                    violations.append(f"forbidden classification present: {classification}")

            if expectation.require_citation_validation and (
                report is None or report.citation_validation_json is None
            ):
                violations.append("citation validation is required")
            if expectation.require_all_sources_in_run_workspace and any(
                "workspace leak" in violation for violation in integrity.violations
            ):
                violations.append("golden case rejected cross-workspace citation provenance")
            if expectation.require_all_claim_evidence_in_run and any(
                "claim evidence outside run" in violation for violation in integrity.violations
            ):
                violations.append("golden case rejected foreign claim evidence")

        return GoldenResearchEvaluation(
            case_id=expectation.case_id,
            run_id=run_id,
            passed=not violations,
            violations=tuple(dict.fromkeys(violations)),
        )


def load_golden_expectations(path: Path) -> list[GoldenResearchExpectation]:
    """Load versioned golden-case acceptance contracts from JSON."""

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise ValueError("Golden research dataset must contain a top-level cases list.")
    return [GoldenResearchExpectation.model_validate(item) for item in payload["cases"]]

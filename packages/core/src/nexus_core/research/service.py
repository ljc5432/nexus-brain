from __future__ import annotations

import json
from collections import defaultdict
from typing import cast
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.research.budget import initial_budget_state
from nexus_core.research.repository import (
    ResearchClaimRepository,
    ResearchEvidenceRepository,
    ResearchReportRepository,
    ResearchRunRepository,
    ResearchStepRepository,
    ResearchSubQuestionRepository,
)
from nexus_core.research.schemas import (
    ResearchClaimClassification,
    ResearchClaimEvidenceRead,
    ResearchClaimRead,
    ResearchEvidenceLinkRead,
    ResearchEvidenceRead,
    ResearchEvidenceRelation,
    ResearchReportRead,
    ResearchRunCreate,
    ResearchRunDetailRead,
    ResearchRunRead,
    ResearchRunStatus,
    ResearchStepRead,
    ResearchStepStatus,
    ResearchSubQuestionRead,
    ResearchSubQuestionStatus,
)
from nexus_core.storage.models import (
    ConversationModel,
    DocumentModel,
    ModelProfileModel,
    ResearchClaimModel,
    ResearchEvidenceItemModel,
    ResearchEvidenceLinkModel,
    ResearchReportModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
    WorkspaceModel,
    utc_now,
)

_TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


class ResearchService:
    """S8 research-run lifecycle, inspection, and external control contract."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.runs = ResearchRunRepository(session)

    def create_run(self, payload: ResearchRunCreate) -> ResearchRunRead:
        self._require_workspace(payload.workspace_id)
        self._require_conversation(payload.conversation_id, workspace_id=payload.workspace_id)
        if payload.generation_model_id is not None:
            self._require_structured_generation_model(payload.generation_model_id)
        if payload.document_ids is not None:
            for document_id in payload.document_ids:
                document = self.session.get(DocumentModel, document_id)
                if (
                    document is None
                    or document.workspace_id != payload.workspace_id
                    or document.archived_at is not None
                    or document.status != "ready"
                ):
                    raise ApiError(
                        code="RESEARCH_DOCUMENT_SCOPE_INVALID",
                        message="Research sources must be ready documents in this workspace.",
                        status_code=409,
                    )

        now = utc_now()
        run = ResearchRunModel(
            budget_state_json=(
                initial_budget_state(payload.budget) if payload.contract_version >= 2 else None
            ),
            id=str(uuid4()),
            workspace_id=payload.workspace_id,
            conversation_id=payload.conversation_id,
            query=payload.query.strip(),
            status="pending",
            current_step=None,
            pause_requested=False,
            cancel_requested=False,
            generation_model_id=payload.generation_model_id,
            scope_json=None,
            contract_version=payload.contract_version,
            allowed_document_ids_json=None
            if payload.document_ids is None
            else json.dumps(list(dict.fromkeys(payload.document_ids))),
            planning_completed_at=None,
            evidence_completed_at=None,
            ledger_completed_at=None,
            report_requested=True,
            synthesis_completed_at=None,
            report_completed_at=None,
            lock_owner=None,
            locked_at=None,
            error_code=None,
            created_at=now,
            started_at=None,
            updated_at=now,
            completed_at=None,
        )
        self.runs.add(run)
        self.session.commit()
        return self._read(run)

    def get_run(self, run_id: str, *, workspace_id: str | None = None) -> ResearchRunRead:
        run = self._require_run(run_id, workspace_id=workspace_id)
        return self._read(run)

    def list_runs(self, workspace_id: str, *, limit: int = 50) -> list[ResearchRunRead]:
        self._require_workspace(workspace_id)
        return [self._read(run) for run in self.runs.list_for_workspace(workspace_id, limit=limit)]

    def get_detail(
        self,
        run_id: str,
        *,
        workspace_id: str | None = None,
    ) -> ResearchRunDetailRead:
        run = self._require_run(run_id, workspace_id=workspace_id)
        steps = ResearchStepRepository(self.session).list_for_run(run_id)
        questions = ResearchSubQuestionRepository(self.session).list_for_run(run_id)
        evidence_repo = ResearchEvidenceRepository(self.session)
        evidence = evidence_repo.list_for_run(run_id)
        evidence_links = evidence_repo.links_for_run(run_id)

        claim_repo = ResearchClaimRepository(self.session)
        claims = claim_repo.list_for_run(run_id)
        claim_relations = claim_repo.evidence_for_claims([claim.id for claim in claims])
        relations_by_claim: dict[str, list[ResearchClaimEvidenceRead]] = defaultdict(list)
        for relation in claim_relations:
            relations_by_claim[relation.claim_id].append(
                ResearchClaimEvidenceRead(
                    evidence_id=relation.evidence_id,
                    relation=cast(ResearchEvidenceRelation, relation.relation),
                )
            )

        report = ResearchReportRepository(self.session).get_for_run(run_id)
        return ResearchRunDetailRead(
            run=self._read(run),
            steps=[self._step_read(step) for step in steps],
            sub_questions=[self._sub_question_read(question) for question in questions],
            evidence=[self._evidence_read(item) for item in evidence],
            evidence_links=[self._evidence_link_read(link) for link in evidence_links],
            claims=[
                self._claim_read(claim, evidence=relations_by_claim.get(claim.id, []))
                for claim in claims
            ],
            report=None if report is None else self._report_read(report),
        )

    def get_report(
        self,
        run_id: str,
        *,
        workspace_id: str | None = None,
    ) -> ResearchReportRead:
        self._require_run(run_id, workspace_id=workspace_id)
        report = ResearchReportRepository(self.session).get_for_run(run_id)
        if report is None or report.citation_validation_json is None or not report.report_markdown:
            raise ApiError(
                code="RESEARCH_REPORT_NOT_READY",
                message="The final research report is not ready yet.",
                status_code=409,
            )
        return self._report_read(report)

    def request_pause(self, run_id: str, *, workspace_id: str | None = None) -> ResearchRunRead:
        run = self._require_run(run_id, workspace_id=workspace_id)
        if run.status in _TERMINAL_STATUSES:
            raise self._terminal_error()
        if run.status == "paused":
            return self._read(run)

        now = utc_now()
        run.pause_requested = True
        run.updated_at = now
        if run.status == "pending":
            run.status = "paused"
            run.current_step = run.current_step or "paused:queued"
            run.lock_owner = None
            run.locked_at = None
        self.session.commit()
        return self._read(run)

    def resume_run(self, run_id: str, *, workspace_id: str | None = None) -> ResearchRunRead:
        run = self._require_run(run_id, workspace_id=workspace_id)
        if run.cancel_requested or run.status == "cancelled":
            raise ApiError(
                code="RESEARCH_RUN_CANCELLED",
                message="A cancelled research run cannot be resumed.",
                status_code=409,
            )
        if run.status in {"completed", "failed"}:
            raise self._terminal_error()
        if run.status != "paused":
            raise ApiError(
                code="RESEARCH_RUN_NOT_PAUSED",
                message="Only a paused research run can be resumed.",
                status_code=409,
            )

        now = utc_now()
        run.pause_requested = False
        run.status = "pending"
        run.lock_owner = None
        run.locked_at = None
        run.updated_at = now
        self.session.commit()
        return self._read(run)

    def request_cancel(self, run_id: str, *, workspace_id: str | None = None) -> ResearchRunRead:
        run = self._require_run(run_id, workspace_id=workspace_id)
        if run.status == "cancelled":
            return self._read(run)
        if run.status in {"completed", "failed"}:
            raise self._terminal_error()

        now = utc_now()
        run.cancel_requested = True
        run.pause_requested = False
        run.updated_at = now
        if run.status in {"pending", "paused"}:
            self.runs.cancel_unfinished_children(run.id, now=now)
            run.status = "cancelled"
            run.current_step = "cancelled"
            run.completed_at = now
            run.lock_owner = None
            run.locked_at = None
        self.session.commit()
        return self._read(run)

    def _require_run(
        self,
        run_id: str,
        *,
        workspace_id: str | None,
    ) -> ResearchRunModel:
        run = self.runs.get(run_id)
        if run is None or (workspace_id is not None and run.workspace_id != workspace_id):
            raise ApiError(
                code="RESEARCH_RUN_NOT_FOUND",
                message="The research run does not exist in this workspace.",
                status_code=404,
            )
        return run

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.session.get(WorkspaceModel, workspace_id)
        if workspace is None or workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="The workspace does not exist or is archived.",
                status_code=404,
            )
        return workspace

    def _require_conversation(
        self,
        conversation_id: str,
        *,
        workspace_id: str,
    ) -> ConversationModel:
        conversation = self.session.get(ConversationModel, conversation_id)
        if (
            conversation is None
            or conversation.workspace_id != workspace_id
            or conversation.archived_at is not None
        ):
            raise ApiError(
                code="CONVERSATION_NOT_FOUND",
                message="The conversation does not exist in this workspace.",
                status_code=404,
            )
        return conversation

    def _require_structured_generation_model(self, model_id: str) -> ModelProfileModel:
        model = self.session.get(ModelProfileModel, model_id)
        if model is None or not model.enabled:
            raise ApiError(
                code="MODEL_NOT_FOUND",
                message="The selected model does not exist or is disabled.",
                status_code=404,
            )
        if not model.can_generate or not model.can_structured_output:
            raise ApiError(
                code="MODEL_STRUCTURED_OUTPUT_UNSUPPORTED",
                message="The selected model does not support structured generation.",
                status_code=409,
            )
        return model

    @staticmethod
    def _terminal_error() -> ApiError:
        return ApiError(
            code="RESEARCH_RUN_TERMINAL",
            message="The research run is already in a terminal state.",
            status_code=409,
        )

    @staticmethod
    def _read(run: ResearchRunModel) -> ResearchRunRead:
        return ResearchRunRead(
            contract_version=run.contract_version,
            evidence_revision=run.evidence_revision,
            ledger_revision=run.ledger_revision,
            assessment_json=run.assessment_json,
            repair_round=run.repair_round,
            retrieval_query_count=run.retrieval_query_count,
            supplemental_query_count=run.supplemental_query_count,
            quality_status=run.quality_status,
            stop_reason=run.stop_reason,
            budget_state_json=run.budget_state_json,
            id=run.id,
            workspace_id=run.workspace_id,
            conversation_id=run.conversation_id,
            query=run.query,
            status=cast(ResearchRunStatus, run.status),
            current_step=run.current_step,
            pause_requested=run.pause_requested,
            cancel_requested=run.cancel_requested,
            generation_model_id=run.generation_model_id,
            scope_json=run.scope_json,
            planning_completed_at=run.planning_completed_at,
            evidence_completed_at=run.evidence_completed_at,
            ledger_completed_at=run.ledger_completed_at,
            report_requested=run.report_requested,
            synthesis_completed_at=run.synthesis_completed_at,
            report_completed_at=run.report_completed_at,
            error_code=run.error_code,
            created_at=run.created_at,
            started_at=run.started_at,
            updated_at=run.updated_at,
            completed_at=run.completed_at,
        )

    @staticmethod
    def _step_read(step: ResearchStepModel) -> ResearchStepRead:
        return ResearchStepRead(
            id=step.id,
            run_id=step.run_id,
            step_key=step.step_key,
            status=cast(ResearchStepStatus, step.status),
            attempt_no=step.attempt_no,
            started_at=step.started_at,
            completed_at=step.completed_at,
            error_code=step.error_code,
            metadata_json=step.metadata_json,
        )

    @staticmethod
    def _sub_question_read(question: ResearchSubQuestionModel) -> ResearchSubQuestionRead:
        return ResearchSubQuestionRead(
            criterion_ids_json=question.criterion_ids_json,
            outcome_status=question.outcome_status,
            task_result_json=question.task_result_json,
            query_history_json=question.query_history_json,
            id=question.id,
            run_id=question.run_id,
            ordinal=question.ordinal,
            question=question.question,
            purpose=question.purpose,
            retrieval_query=question.retrieval_query,
            status=cast(ResearchSubQuestionStatus, question.status),
            retrieval_trace_json=question.retrieval_trace_json,
            created_at=question.created_at,
            updated_at=question.updated_at,
        )

    @staticmethod
    def _evidence_read(item: ResearchEvidenceItemModel) -> ResearchEvidenceRead:
        return ResearchEvidenceRead(
            id=item.id,
            run_id=item.run_id,
            workspace_id=item.workspace_id,
            document_id=item.document_id,
            document_title_snapshot=item.document_title_snapshot,
            chunk_id=item.chunk_id,
            chunk_index=item.chunk_index,
            page=item.page,
            element_id=item.element_id,
            parent_key=item.parent_key,
            excerpt=item.excerpt,
            normalized_fingerprint=item.normalized_fingerprint,
            source_metadata_json=item.source_metadata_json,
            created_at=item.created_at,
        )

    @staticmethod
    def _evidence_link_read(link: ResearchEvidenceLinkModel) -> ResearchEvidenceLinkRead:
        return ResearchEvidenceLinkRead(
            id=link.id,
            sub_question_id=link.sub_question_id,
            evidence_id=link.evidence_id,
            final_rank=link.final_rank,
            dense_score=link.dense_score,
            lexical_score=link.lexical_score,
            fusion_score=link.fusion_score,
            rerank_score=link.rerank_score,
        )

    @staticmethod
    def _claim_read(
        claim: ResearchClaimModel,
        *,
        evidence: list[ResearchClaimEvidenceRead],
    ) -> ResearchClaimRead:
        return ResearchClaimRead(
            id=claim.id,
            run_id=claim.run_id,
            ordinal=claim.ordinal,
            claim=claim.claim,
            classification=cast(ResearchClaimClassification, claim.classification),
            evidence=evidence,
            created_at=claim.created_at,
        )

    @staticmethod
    def _report_read(report: ResearchReportModel) -> ResearchReportRead:
        return ResearchReportRead(
            evidence_revision=report.evidence_revision,
            semantic_review_json=report.semantic_review_json,
            id=report.id,
            run_id=report.run_id,
            executive_summary=report.executive_summary,
            findings_json=report.findings_json,
            conflicts_uncertainty=report.conflicts_uncertainty,
            conclusion=report.conclusion,
            report_markdown=report.report_markdown,
            citation_validation_json=report.citation_validation_json,
            created_at=report.created_at,
            updated_at=report.updated_at,
        )

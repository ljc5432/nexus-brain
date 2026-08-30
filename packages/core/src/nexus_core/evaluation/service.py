from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.evaluation.compare import EvaluationComparator
from nexus_core.evaluation.datasets import EvalDatasetRegistry, canonical_json, dataset_fingerprint
from nexus_core.evaluation.judge import ModelGatewaySemanticJudge
from nexus_core.evaluation.repository import (
    EvalCaseResultRepository,
    EvalMetricResultRepository,
    EvalRunRepository,
    FeedbackCandidateRepository,
    ReleaseGateRunRepository,
)
from nexus_core.evaluation.runner import EvaluationRunner
from nexus_core.evaluation.schemas import (
    EvalCaseDefinition,
    EvalCaseResultRead,
    EvalComparison,
    EvalDatasetSummaryRead,
    EvalMetricResultRead,
    EvalRunCreate,
    EvalRunDetailRead,
    EvalRunRead,
    EvalRunResult,
    FeedbackCandidateCreate,
    FeedbackCandidateRead,
    FeedbackCandidateReview,
    ReleaseGateDecision,
)
from nexus_core.model_gateway import ModelGatewayRuntime, ModelService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ActionRunModel,
    EvalRunModel,
    FeedbackCandidateModel,
    ReleaseGateRunModel,
    ResearchRunModel,
    WorkspaceModel,
    utc_now,
)


class EvaluationService:
    """Product-facing S10 evaluation facade over the durable runner and result store."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        repository_root: Path,
    ) -> None:
        self.storage = storage
        self.model_runtime = model_runtime
        self.repository_root = repository_root
        self.registry = EvalDatasetRegistry(repository_root / "evals" / "datasets")

    def list_datasets(self) -> list[EvalDatasetSummaryRead]:
        return [
            EvalDatasetSummaryRead(
                dataset_id=item.dataset_id,
                version=item.version,
                name=item.name,
                description=item.description,
                case_count=len(item.cases),
                subjects=sorted({case.subject for case in item.cases}),
                fingerprint=dataset_fingerprint(item),
            )
            for item in self.registry.list()
        ]

    def list_runs(self, *, limit: int = 50) -> list[EvalRunRead]:
        with self.storage.session() as session:
            runs = EvalRunRepository(session).list_recent(limit=limit)
            gate_repo = ReleaseGateRunRepository(session)
            return [self._run_read(run, gate_repo.get_for_eval_run(run.id)) for run in runs]

    def get_run(self, run_id: str) -> EvalRunDetailRead:
        with self.storage.session() as session:
            run = EvalRunRepository(session).get(run_id)
            if run is None:
                raise ApiError(
                    code="EVAL_RUN_NOT_FOUND",
                    message="The evaluation run does not exist.",
                    status_code=404,
                )
            gate_row = ReleaseGateRunRepository(session).get_for_eval_run(run_id)
            cases = EvalCaseResultRepository(session).list_for_run(run_id)
            metrics = EvalMetricResultRepository(session).list_for_run(run_id)

            try:
                snapshot = json.loads(run.subject_snapshot_json)
            except json.JSONDecodeError as error:
                raise ApiError(
                    code="EVAL_PERSISTED_RESULT_INVALID",
                    message="The persisted evaluation snapshot is invalid.",
                    status_code=500,
                ) from error

            gate = None
            if gate_row is not None:
                try:
                    gate = ReleaseGateDecision.model_validate(json.loads(gate_row.summary_json))
                except ValueError as error:
                    raise ApiError(
                        code="EVAL_PERSISTED_RESULT_INVALID",
                        message="The persisted release gate result is invalid.",
                        status_code=500,
                    ) from error

            return EvalRunDetailRead(
                run=self._run_read(run, gate_row),
                subject_snapshot=snapshot,
                cases=[
                    EvalCaseResultRead.model_validate(
                        {
                            "id": row.id,
                            "case_id": row.case_id,
                            "subject": row.subject,
                            "adapter": row.adapter,
                            "status": row.status,
                            "source_run_id": row.source_run_id,
                            "output": _json_object(row.output_json),
                            "violations": _json_string_list(row.violations_json),
                            "duration_ms": row.duration_ms,
                            "error_code": row.error_code,
                            "created_at": row.created_at,
                        }
                    )
                    for row in cases
                ],
                metrics=[
                    EvalMetricResultRead.model_validate(
                        {
                            "metric_key": row.metric_key,
                            "value": row.value,
                            "aggregation": row.aggregation,
                            "sample_count": row.sample_count,
                            "scope": row.scope,
                        }
                    )
                    for row in metrics
                ],
                gate=gate,
            )

    async def run(self, payload: EvalRunCreate) -> EvalRunResult:
        semantic_judge = self._semantic_judge()
        runner = EvaluationRunner(
            storage=self.storage,
            dataset_registry=self.registry,
            repository_root=self.repository_root,
            semantic_judge=semantic_judge,
        )
        return await runner.run(
            payload.dataset_id,
            version=payload.version,
            bindings=payload.bindings,
            label=payload.label,
            baseline_run_id=payload.baseline_run_id,
            code_revision=payload.code_revision,
            snapshot_config=payload.snapshot_config,
            strict_gate=payload.strict_gate,
        )

    def compare(self, baseline_run_id: str, candidate_run_id: str) -> EvalComparison:
        return EvaluationComparator(storage=self.storage).compare(
            baseline_run_id,
            candidate_run_id,
        )

    def create_feedback(self, payload: FeedbackCandidateCreate) -> FeedbackCandidateRead:
        now = utc_now()
        with self.storage.session() as session:
            self._validate_feedback_source(
                session,
                payload.workspace_id,
                payload.source_type,
                payload.source_run_id,
            )
            row = FeedbackCandidateModel(
                id=str(uuid4()),
                workspace_id=payload.workspace_id,
                source_type=payload.source_type,
                source_run_id=payload.source_run_id,
                rating=payload.rating,
                reason=payload.reason,
                status="pending",
                proposed_case_json=(
                    None
                    if payload.proposed_case is None
                    else canonical_json(payload.proposed_case.model_dump(mode="json"))
                ),
                confirmed_case_json=None,
                reviewer_note=None,
                created_at=now,
                updated_at=now,
                reviewed_at=None,
            )
            FeedbackCandidateRepository(session).add(row)
            session.commit()
            return self._feedback_read(row)

    def list_feedback(self, workspace_id: str, *, limit: int = 100) -> list[FeedbackCandidateRead]:
        with self.storage.session() as session:
            if session.get(WorkspaceModel, workspace_id) is None:
                raise ApiError(
                    code="WORKSPACE_NOT_FOUND",
                    message="The workspace does not exist.",
                    status_code=404,
                )
            rows = FeedbackCandidateRepository(session).list_for_workspace(
                workspace_id,
                limit=limit,
            )
            return [self._feedback_read(row) for row in rows]

    def review_feedback(
        self,
        candidate_id: str,
        payload: FeedbackCandidateReview,
        *,
        workspace_id: str,
    ) -> FeedbackCandidateRead:
        with self.storage.session() as session:
            row = FeedbackCandidateRepository(session).get(candidate_id)
            if row is None or row.workspace_id != workspace_id:
                raise ApiError(
                    code="EVAL_FEEDBACK_NOT_FOUND",
                    message="The feedback candidate does not exist in this workspace.",
                    status_code=404,
                )
            if row.status != "pending":
                raise ApiError(
                    code="EVAL_FEEDBACK_ALREADY_REVIEWED",
                    message="This feedback candidate has already been reviewed.",
                    status_code=409,
                )
            now = utc_now()
            row.status = "confirmed" if payload.decision == "confirm" else "rejected"
            row.confirmed_case_json = (
                None
                if payload.confirmed_case is None
                else canonical_json(payload.confirmed_case.model_dump(mode="json"))
            )
            row.reviewer_note = payload.reviewer_note
            row.updated_at = now
            row.reviewed_at = now
            session.commit()
            return self._feedback_read(row)

    def _semantic_judge(self) -> ModelGatewaySemanticJudge | None:
        with self.storage.session() as session:
            settings = ModelService(session, self.model_runtime).get_settings()
        if settings.default_generation_model_id is None:
            return None
        return ModelGatewaySemanticJudge(
            storage=self.storage,
            model_runtime=self.model_runtime,
            model_id=settings.default_generation_model_id,
        )

    @staticmethod
    def _run_read(
        run: EvalRunModel,
        gate_row: ReleaseGateRunModel | None,
    ) -> EvalRunRead:
        return EvalRunRead.model_validate(
            {
                "id": run.id,
                "dataset_id": run.dataset_id,
                "dataset_version": run.dataset_version,
                "label": run.label,
                "baseline_run_id": run.baseline_run_id,
                "status": run.status,
                "subject_fingerprint": run.subject_fingerprint,
                "gate_status": None if gate_row is None else gate_row.status,
                "created_at": run.created_at,
                "updated_at": run.updated_at,
                "completed_at": run.completed_at,
            }
        )

    @staticmethod
    def _feedback_read(row: FeedbackCandidateModel) -> FeedbackCandidateRead:
        return FeedbackCandidateRead.model_validate(
            {
                "id": row.id,
                "workspace_id": row.workspace_id,
                "source_type": row.source_type,
                "source_run_id": row.source_run_id,
                "rating": row.rating,
                "reason": row.reason,
                "status": row.status,
                "proposed_case": _optional_case(row.proposed_case_json),
                "confirmed_case": _optional_case(row.confirmed_case_json),
                "reviewer_note": row.reviewer_note,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "reviewed_at": row.reviewed_at,
            }
        )

    @staticmethod
    def _validate_feedback_source(
        session: Session,
        workspace_id: str,
        source_type: str,
        source_run_id: str,
    ) -> None:
        if session.get(WorkspaceModel, workspace_id) is None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="The workspace does not exist.",
                status_code=404,
            )
        if source_type == "research":
            research_run = session.get(ResearchRunModel, source_run_id)
            if research_run is None or research_run.workspace_id != workspace_id:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The Research run does not exist in this workspace.",
                    status_code=404,
                )
        if source_type == "action":
            action_run = session.get(ActionRunModel, source_run_id)
            if action_run is None or action_run.workspace_id != workspace_id:
                raise ApiError(
                    code="ACTION_RUN_NOT_FOUND",
                    message="The Action run does not exist in this workspace.",
                    status_code=404,
                )


def _json_object(value: str) -> dict[str, object]:
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _json_string_list(value: str) -> list[str]:
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return ["persisted violations payload is invalid JSON"]
    if not isinstance(payload, list):
        return ["persisted violations payload is not a list"]
    return [str(item) for item in payload]


def _optional_case(value: str | None) -> EvalCaseDefinition | None:
    if value is None:
        return None
    try:
        return EvalCaseDefinition.model_validate(json.loads(value))
    except ValueError:
        return None

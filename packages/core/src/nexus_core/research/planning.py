from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.model_gateway import ModelGatewayRuntime, ModelService
from nexus_core.research.prompts import build_decomposition_prompt, build_scope_prompt
from nexus_core.research.repository import ResearchStepRepository, ResearchSubQuestionRepository
from nexus_core.research.schemas import (
    ResearchDecompositionOutput,
    ResearchScopeOutput,
    ResearchSubQuestionDraft,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ModelProfileModel,
    ModelSettingsModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
    utc_now,
)

SCOPE_STEP_KEY = "scope_problem"
DECOMPOSE_STEP_KEY = "decompose"


@dataclass(frozen=True, slots=True)
class PlanningResult:
    scope: ResearchScopeOutput
    decomposition: ResearchDecompositionOutput
    sub_question_ids: list[str]


class ResearchPlanningCoordinator:
    """Persisted, idempotent planning operations used by the S8 ResearchGraph nodes."""

    def __init__(self, *, storage: StorageRuntime, model_runtime: ModelGatewayRuntime) -> None:
        self.storage = storage
        self.model_runtime = model_runtime

    async def scope(self, run_id: str) -> ResearchScopeOutput:
        existing = self._load_scope(run_id)
        if existing is not None:
            return existing

        query, model_id, step_id = self._begin_model_step(run_id, SCOPE_STEP_KEY)
        try:
            with self.storage.session() as session:
                result = await ModelService(session, self.model_runtime).generate_structured(
                    model_id=model_id,
                    input_text=build_scope_prompt(query),
                    response_model=ResearchScopeOutput,
                    max_output_tokens=900,
                    temperature=0.0,
                    schema_name="research_scope",
                )
            scope = result.output
            fallback_reason: str | None = None
        except ApiError as error:
            if error.code not in {
                "MODEL_STRUCTURED_OUTPUT_EMPTY",
                "MODEL_STRUCTURED_OUTPUT_INVALID",
            }:
                self._fail_step(run_id, step_id, error.code)
                raise
            scope = ResearchScopeOutput(
                goal=query,
                constraints=["Use workspace evidence only."],
                success_criteria=[
                    "Answer the research question with grounded evidence and mark insufficient "
                    "evidence explicitly."
                ],
            )
            fallback_reason = error.code

        self._persist_scope(run_id, step_id, scope, fallback_reason=fallback_reason)
        return scope

    async def decompose(
        self,
        run_id: str,
        *,
        scope: ResearchScopeOutput,
    ) -> tuple[ResearchDecompositionOutput, list[str]]:
        existing = self._load_decomposition(run_id)
        if existing is not None:
            return existing

        query, model_id, step_id = self._begin_model_step(run_id, DECOMPOSE_STEP_KEY)
        try:
            with self.storage.session() as session:
                result = await ModelService(session, self.model_runtime).generate_structured(
                    model_id=model_id,
                    input_text=build_decomposition_prompt(query, scope),
                    response_model=ResearchDecompositionOutput,
                    max_output_tokens=4096,
                    temperature=0.0,
                    schema_name="research_decomposition",
                )
            decomposition = result.output
            fallback_reason: str | None = None
        except ApiError as error:
            if error.code not in {
                "MODEL_STRUCTURED_OUTPUT_EMPTY",
                "MODEL_STRUCTURED_OUTPUT_INVALID",
            }:
                self._fail_step(run_id, step_id, error.code)
                raise
            decomposition = ResearchDecompositionOutput(
                sub_questions=[
                    ResearchSubQuestionDraft(
                        question=query,
                        purpose="Collect sufficient workspace evidence to answer the original "
                        "research question.",
                        retrieval_query=query,
                    )
                ]
            )
            fallback_reason = error.code

        ids = self._persist_decomposition(
            run_id,
            step_id,
            decomposition,
            fallback_reason=fallback_reason,
        )
        return decomposition, ids

    def _load_scope(self, run_id: str) -> ResearchScopeOutput | None:
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if run.scope_json is None:
                return None
            return ResearchScopeOutput.model_validate_json(run.scope_json)

    def _load_decomposition(
        self, run_id: str
    ) -> tuple[ResearchDecompositionOutput, list[str]] | None:
        with self.storage.session() as session:
            self._require_run(session, run_id)
            rows = ResearchSubQuestionRepository(session).list_for_run(run_id)
            if not rows:
                return None
            output = ResearchDecompositionOutput(
                sub_questions=[
                    ResearchSubQuestionDraft(
                        question=row.question,
                        purpose=row.purpose or "Research",
                        retrieval_query=row.retrieval_query or row.question,
                    )
                    for row in rows
                ]
            )
            return output, [row.id for row in rows]

    def _begin_model_step(self, run_id: str, step_key: str) -> tuple[str, str, str]:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            model_id = self._resolve_model_id(session, run)
            steps = ResearchStepRepository(session)
            step = ResearchStepModel(
                id=str(uuid4()),
                run_id=run_id,
                step_key=step_key,
                status="running",
                attempt_no=steps.next_attempt_no(run_id, step_key),
                started_at=now,
                completed_at=None,
                error_code=None,
                metadata_json=None,
            )
            steps.add(step)
            run.current_step = step_key
            run.updated_at = now
            session.commit()
            return run.query, model_id, step.id

    def _persist_scope(
        self,
        run_id: str,
        step_id: str,
        scope: ResearchScopeOutput,
        *,
        fallback_reason: str | None,
    ) -> None:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            step = session.get(ResearchStepModel, step_id)
            if step is None:
                raise RuntimeError("Research scope step disappeared before persistence.")
            run.scope_json = scope.model_dump_json()
            run.current_step = "scope.completed"
            run.updated_at = now
            step.status = "completed"
            step.completed_at = now
            step.metadata_json = self._step_metadata(fallback_reason)
            session.commit()

    def _persist_decomposition(
        self,
        run_id: str,
        step_id: str,
        decomposition: ResearchDecompositionOutput,
        *,
        fallback_reason: str | None,
    ) -> list[str]:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            step = session.get(ResearchStepModel, step_id)
            if step is None:
                raise RuntimeError("Research decomposition step disappeared before persistence.")

            repo = ResearchSubQuestionRepository(session)
            existing = repo.list_for_run(run_id)
            if existing:
                ids = [row.id for row in existing]
            else:
                rows = [
                    ResearchSubQuestionModel(
                        id=str(uuid4()),
                        run_id=run_id,
                        ordinal=index,
                        question=item.question.strip(),
                        purpose=item.purpose.strip(),
                        retrieval_query=item.retrieval_query.strip(),
                        status="pending",
                        retrieval_trace_json=None,
                        created_at=now,
                        updated_at=now,
                    )
                    for index, item in enumerate(decomposition.sub_questions, start=1)
                ]
                repo.add_all(rows)
                ids = [row.id for row in rows]

            run.current_step = "decomposition.completed"
            run.updated_at = now
            step.status = "completed"
            step.completed_at = now
            step.metadata_json = self._step_metadata(fallback_reason)
            session.commit()
            return ids

    def _fail_step(self, run_id: str, step_id: str, error_code: str) -> None:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            step = session.get(ResearchStepModel, step_id)
            if step is not None:
                step.status = "failed"
                step.completed_at = now
                step.error_code = error_code
            run.error_code = error_code
            run.updated_at = now
            session.commit()

    @staticmethod
    def _resolve_model_id(session: Session, run: ResearchRunModel) -> str:
        model_id = run.generation_model_id
        if model_id is None:
            settings = session.get(ModelSettingsModel, 1)
            model_id = None if settings is None else settings.default_generation_model_id
        if model_id is None:
            raise ApiError(
                code="MODEL_DEFAULT_NOT_CONFIGURED",
                message="No default generation model is configured for research planning.",
                status_code=409,
            )
        model = session.get(ModelProfileModel, model_id)
        if model is None or not model.enabled:
            raise ApiError(
                code="MODEL_NOT_FOUND",
                message="The research generation model does not exist or is disabled.",
                status_code=404,
            )
        if not model.can_generate or not model.can_structured_output:
            raise ApiError(
                code="MODEL_STRUCTURED_OUTPUT_UNSUPPORTED",
                message="The research generation model does not support structured output.",
                status_code=409,
            )
        return model_id

    @staticmethod
    def _require_run(session: Session, run_id: str) -> ResearchRunModel:
        run = session.get(ResearchRunModel, run_id)
        if run is None:
            raise ApiError(
                code="RESEARCH_RUN_NOT_FOUND",
                message="The research run does not exist.",
                status_code=404,
            )
        return run

    @staticmethod
    def _step_metadata(fallback_reason: str | None) -> str | None:
        if fallback_reason is None:
            return None
        return json.dumps(
            {"fallback": True, "reason": fallback_reason},
            sort_keys=True,
            separators=(",", ":"),
        )

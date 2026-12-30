from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from time import perf_counter

from nexus_core.errors import ApiError
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.model_gateway.request_guard import bind_request_guard
from nexus_core.observability import record_event
from nexus_core.request_context import (
    bind_operation_id,
    bind_run_id,
    bind_trace_id,
    reset_operation_id,
    reset_run_id,
    reset_trace_id,
)
from nexus_core.research.budget import ResearchRequestBudget
from nexus_core.research.repository import (
    ResearchRunRepository,
    ResearchSubQuestionRepository,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ResearchStepModel, ResearchSubQuestionModel, utc_now
from sqlalchemy import select

from nexus_agent_runtime.research_graph.runtime import ResearchGraphRuntime


class ResearchProcessor:
    """Durable worker shell for S8 ResearchGraph reliability and final report execution."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        checkpoint_path: Path,
        vector_index: VectorIndex | None = None,
    ) -> None:
        self.storage = storage
        self.graph = ResearchGraphRuntime(
            storage=storage,
            model_runtime=model_runtime,
            vector_index=vector_index,
            checkpoint_path=checkpoint_path,
        )

    async def start(self) -> None:
        await self.graph.start()

    async def close(self) -> None:
        await self.graph.close()

    def recover_interrupted_runs(self) -> int:
        now = utc_now()
        recovered = 0
        with self.storage.session() as session:
            runs = ResearchRunRepository(session)
            sub_questions = ResearchSubQuestionRepository(session)
            for run in runs.running_unfinished():
                if run.cancel_requested:
                    runs.cancel_unfinished_children(run.id, now=now)
                else:
                    running_steps = session.scalars(
                        select(ResearchStepModel).where(
                            ResearchStepModel.run_id == run.id,
                            ResearchStepModel.status == "running",
                        )
                    )
                    for step in running_steps:
                        step.status = "failed"
                        step.completed_at = now
                        step.error_code = "RESEARCH_INTERRUPTED"

                    for question in sub_questions.running_for_run(run.id):
                        question.status = "pending"
                        question.updated_at = now

                if run.cancel_requested:
                    run.status = "cancelled"
                    run.current_step = "cancelled"
                    run.completed_at = now
                    run.error_code = None
                elif run.pause_requested:
                    run.status = "paused"
                    current = run.current_step or "resume"
                    if not current.startswith("paused:"):
                        current = f"paused:{current}"
                    run.current_step = current
                else:
                    run.status = "pending"
                    run.error_code = "RESEARCH_INTERRUPTED"
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                recovered += 1
            session.commit()
        return recovered

    async def run_once(self, *, worker_id: str) -> bool:
        now = utc_now()
        with self.storage.session() as session:
            run = ResearchRunRepository(session).claim_next_for_execution(
                worker_id=worker_id,
                now=now,
            )
            if run is None:
                return False
            run_id = run.id
            workspace_id = run.workspace_id
            conversation_id = run.conversation_id
            bounded = run.contract_version >= 2
            resume_from_interrupt = bool(
                (run.current_step and run.current_step.startswith("paused:"))
                or run.current_step
                in {"planning.ready", "evidence.ready", "ledger.ready", "synthesis.ready"}
            )

        started = perf_counter()
        run_token = bind_run_id(run_id)
        trace_token = bind_trace_id(run_id)
        operation_token = bind_operation_id(run_id)
        error_code: str | None = None
        record_event(
            "research.started",
            component="research",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={"resume_from_interrupt": resume_from_interrupt},
        )
        try:
            with (
                bind_request_guard(ResearchRequestBudget(self.storage, run_id))
                if bounded
                else nullcontext()
            ):
                await self.graph.execute(
                    run_id=run_id,
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    resume_from_interrupt=resume_from_interrupt,
                )
        except ApiError as error:
            error_code = error.code
            if self._fail_run(run_id, error.code):
                error_code = None
        except Exception:
            error_code = "RESEARCH_INTERNAL_ERROR"
            if self._fail_run(run_id, error_code):
                error_code = None
        finally:
            status = self._status(run_id)
            event = {
                "cancelled": "research.cancelled",
                "paused": "research.paused",
                "failed": "research.failed",
            }.get(status, "research.checkpointed")
            record_event(
                event,
                component="research",
                status="failed" if status == "failed" else "ok",
                duration_ms=round((perf_counter() - started) * 1000),
                metric="research.execution",
                error_code=error_code,
                workspace_id=workspace_id,
                operation_id=run_id,
                attributes={"run_status": status},
            )
            reset_operation_id(operation_token)
            reset_trace_id(trace_token)
            reset_run_id(run_token)
        return True

    def _fail_run(self, run_id: str, error_code: str) -> bool:
        """Persist a terminal worker failure, giving an observed cancel request priority.

        A cancel request can arrive while a provider/model call is already in flight. In that
        race the active coordinator may persist its step failure before control returns here.
        Once cancellation has been requested, the run must still converge to the cancelled
        terminal state rather than letting the provider failure overwrite user intent.

        Returns True when cancellation won the race so callers can avoid reporting the
        provider error as the terminal research error.
        """

        now = utc_now()
        with self.storage.session() as session:
            runs = ResearchRunRepository(session)
            run = runs.get(run_id)
            if run is None:
                return False
            if run.status in {"cancelled", "paused", "completed"}:
                return run.status == "cancelled"

            if run.cancel_requested:
                runs.cancel_unfinished_children(run_id, now=now)

                # The in-flight coordinator can mark its current step failed immediately
                # before this worker-level terminalization runs. Reclassify only that latest
                # current-step failure from this exception; historical failures remain
                # available for diagnostics and restart accounting.
                current_step = run.current_step
                failed_step = None
                if current_step:
                    failed_step = session.scalar(
                        select(ResearchStepModel)
                        .where(
                            ResearchStepModel.run_id == run_id,
                            ResearchStepModel.step_key == current_step,
                            ResearchStepModel.status == "failed",
                            ResearchStepModel.error_code == error_code,
                        )
                        .order_by(ResearchStepModel.attempt_no.desc())
                        .limit(1)
                    )
                if failed_step is None:
                    failed_step = session.scalar(
                        select(ResearchStepModel)
                        .where(
                            ResearchStepModel.run_id == run_id,
                            ResearchStepModel.status == "failed",
                            ResearchStepModel.error_code == error_code,
                        )
                        .order_by(
                            ResearchStepModel.completed_at.desc(),
                            ResearchStepModel.started_at.desc(),
                        )
                        .limit(1)
                    )
                if failed_step is not None:
                    failed_step.status = "cancelled"
                    failed_step.completed_at = failed_step.completed_at or now
                    failed_step.error_code = None

                run.status = "cancelled"
                run.current_step = "cancelled"
                run.completed_at = now
                run.error_code = None
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                session.commit()
                return True

            budget_stop = error_code.startswith(
                ("RESEARCH_BUDGET", "RESEARCH_USAGE")
            ) or error_code in {"RESEARCH_PRICE_REQUIRED", "RESEARCH_OUTPUT_LIMIT_REQUIRED"}
            if run.pause_requested or budget_stop:
                for question in session.scalars(
                    select(ResearchSubQuestionModel).where(
                        ResearchSubQuestionModel.run_id == run_id,
                        ResearchSubQuestionModel.status == "failed",
                    )
                ):
                    failed_attempt = session.scalar(
                        select(ResearchStepModel)
                        .where(
                            ResearchStepModel.run_id == run_id,
                            ResearchStepModel.step_key == f"retrieve:{question.id}",
                            ResearchStepModel.status == "failed",
                            ResearchStepModel.error_code == error_code,
                        )
                        .order_by(ResearchStepModel.attempt_no.desc())
                        .limit(1)
                    )
                    if failed_attempt is not None:
                        question.status = "pending"
                        question.updated_at = now
                run.status = "paused"
                current = run.current_step or "resume"
                run.current_step = current if current.startswith("paused:") else f"paused:{current}"
                run.stop_reason = error_code
                run.error_code = None
                run.quality_status = "partial"
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                session.commit()
                return True
            run.status = "failed"
            run.error_code = error_code
            run.completed_at = now
            run.lock_owner = None
            run.locked_at = None
            run.updated_at = now
            session.commit()
            return False

    def _status(self, run_id: str) -> str:
        with self.storage.session() as session:
            run = ResearchRunRepository(session).get(run_id)
            return "missing" if run is None else run.status

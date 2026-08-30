from __future__ import annotations

from pathlib import Path
from time import perf_counter

from nexus_core.action import ToolRegistry, build_builtin_tool_registry
from nexus_core.action.orchestration import ActionExecutionCoordinator
from nexus_core.action.repository import (
    ActionApprovalRepository,
    ActionRunRepository,
    ActionStepRepository,
)
from nexus_core.errors import ApiError
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.observability import record_event
from nexus_core.paths import AppPaths
from nexus_core.request_context import (
    bind_operation_id,
    bind_run_id,
    bind_trace_id,
    reset_operation_id,
    reset_run_id,
    reset_trace_id,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import utc_now

from nexus_agent_runtime.action_graph.runtime import ActionGraphRuntime


class ActionProcessor:
    """Durable S9 worker shell with restart recovery and cancel-priority terminalization."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        vector_index: VectorIndex | None,
        app_paths: AppPaths,
        checkpoint_path: Path,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.storage = storage
        resolved_registry = registry or build_builtin_tool_registry()
        self.graph = ActionGraphRuntime(
            storage=storage,
            model_runtime=model_runtime,
            vector_index=vector_index,
            app_paths=app_paths,
            checkpoint_path=checkpoint_path,
            registry=resolved_registry,
        )
        self.execution = ActionExecutionCoordinator(
            storage=storage,
            registry=resolved_registry,
            model_runtime=model_runtime,
            vector_index=vector_index,
            app_paths=app_paths,
        )

    async def start(self) -> None:
        await self.graph.start()

    async def close(self) -> None:
        await self.graph.close()

    def recover_interrupted_runs(self) -> int:
        now = utc_now()
        recovered = 0
        with self.storage.session() as session:
            runs = ActionRunRepository(session)
            for run in runs.running_unfinished():
                if run.cancel_requested:
                    runs.cancel_unfinished_children(run.id, now=now)
                    run.status = "cancelled"
                    run.current_step = "cancelled"
                    run.completed_at = now
                    run.error_code = None
                else:
                    # Planning/model calls are safe to retry as a new durable attempt. Tool calls
                    # stay intact: the idempotency ledger will recover committed side effects or
                    # safely retry the same ToolCall row after restart.
                    for step in ActionStepRepository(session).list_for_run(run.id):
                        if step.status == "running" and step.step_key.startswith("plan_action"):
                            step.status = "failed"
                            step.completed_at = now
                            step.error_code = "ACTION_INTERRUPTED"
                    run.status = "pending"
                    run.error_code = "ACTION_INTERRUPTED"
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                recovered += 1
            session.commit()
        return recovered

    async def run_once(self, *, worker_id: str) -> bool:
        now = utc_now()
        with self.storage.session() as session:
            run = ActionRunRepository(session).claim_next_for_execution(
                worker_id=worker_id, now=now
            )
            if run is None:
                return False
            run_id = run.id
            workspace_id = run.workspace_id
            has_resolved_approval = any(
                approval.status == "resolved"
                for approval in ActionApprovalRepository(session).list_for_run(run_id)
            )
            resume_from_interrupt = bool(
                (run.current_step and run.current_step.startswith("approval.resolved:"))
                or (run.current_step == "approval_boundary" and has_resolved_approval)
            )

        started = perf_counter()
        run_token = bind_run_id(run_id)
        trace_token = bind_trace_id(run_id)
        operation_token = bind_operation_id(run_id)
        error_code: str | None = None
        record_event(
            "action.started",
            component="action",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={"resume_from_interrupt": resume_from_interrupt},
        )
        try:
            await self.graph.execute(
                run_id=run_id,
                workspace_id=workspace_id,
                resume_from_interrupt=resume_from_interrupt,
            )
        except ApiError as error:
            error_code = error.code
            if self.execution.fail_run(run_id, error.code):
                error_code = None
        except Exception:
            error_code = "ACTION_INTERNAL_ERROR"
            if self.execution.fail_run(run_id, error_code):
                error_code = None
        finally:
            status = self._status(run_id)
            event = {
                "waiting_approval": "action.waiting_approval",
                "cancelled": "action.cancelled",
                "completed": "action.completed",
                "failed": "action.failed",
            }.get(status, "action.checkpointed")
            record_event(
                event,
                component="action",
                status="failed" if status == "failed" else "ok",
                duration_ms=round((perf_counter() - started) * 1000),
                metric="action.execution",
                error_code=error_code,
                workspace_id=workspace_id,
                operation_id=run_id,
                attributes={"run_status": status},
            )
            reset_operation_id(operation_token)
            reset_trace_id(trace_token)
            reset_run_id(run_token)
        return True

    def _status(self, run_id: str) -> str:
        with self.storage.session() as session:
            run = ActionRunRepository(session).get(run_id)
            return "missing" if run is None else run.status

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy.orm import Session

from nexus_core.action.builtins import ARTIFACT_WRITE, TASK_WRITE, WORKSPACE_READ
from nexus_core.action.contracts import ToolInvocationContext
from nexus_core.action.execution import ToolExecutionService
from nexus_core.action.registry import ToolRegistry
from nexus_core.action.repository import (
    ActionApprovalRepository,
    ActionRunRepository,
    ActionStepRepository,
    ArtifactRepository,
    TaskRepository,
    ToolCallRepository,
)
from nexus_core.action.retrieval_adapter import RetrievalWorkspaceSearchBackend
from nexus_core.action.sandbox import WorkspaceSandbox
from nexus_core.action.schemas import (
    ActionPlanStep,
    ArtifactOutput,
    PersistedActionPlan,
    TaskOutput,
    ToolIdempotencyMode,
    ToolPolicyDecision,
)
from nexus_core.action.verification import ActionResultVerifier
from nexus_core.errors import ApiError
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.observability import record_event
from nexus_core.paths import AppPaths
from nexus_core.retrieval.service import ModelGatewayQueryEmbedder, RetrievalService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ActionApprovalModel,
    ActionRunModel,
    ActionStepModel,
    ArtifactModel,
    ArtifactVersionModel,
    TaskModel,
    ToolCallModel,
    utc_now,
)

MAX_TOOL_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class PlannedStepSelection:
    revision: int
    ordinal: int
    step: ActionPlanStep


@dataclass(frozen=True, slots=True)
class PreparationResult:
    outcome: str
    tool_call_id: str
    approval_id: str | None = None
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    tool_call_id: str
    result_ref: str | None
    recovered: bool
    attempt_no: int


class ActionExecutionCoordinator:
    """Persist tool intent before execution and enforce policy/idempotency/result verification."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        registry: ToolRegistry,
        model_runtime: ModelGatewayRuntime,
        vector_index: VectorIndex | None,
        app_paths: AppPaths,
    ) -> None:
        self.storage = storage
        self.registry = registry
        self.model_runtime = model_runtime
        self.vector_index = vector_index
        self.app_paths = app_paths
        self.execution = ToolExecutionService(registry)
        self.verifier = ActionResultVerifier()

    def next_planned_step(self, run_id: str) -> PlannedStepSelection | None:
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if not run.plan_json:
                raise ApiError(
                    code="ACTION_PLAN_NOT_READY",
                    message="The action plan has not been persisted.",
                    status_code=409,
                )
            persisted = PersistedActionPlan.model_validate_json(run.plan_json)
            steps = ActionStepRepository(session)
            for ordinal, plan_step in enumerate(persisted.plan.steps, start=1):
                key = _tool_step_key(persisted.revision, ordinal)
                latest = steps.latest_for_key(run_id, key)
                if latest is not None and latest.status == "completed":
                    continue
                if latest is not None and latest.status in {"failed", "cancelled"}:
                    raise ApiError(
                        code="ACTION_STEP_TERMINAL_INCOMPLETE",
                        message=(
                            "The current plan contains a failed or cancelled step "
                            "and cannot advance."
                        ),
                        status_code=409,
                        details={"step_key": key, "status": latest.status},
                    )
                return PlannedStepSelection(
                    revision=persisted.revision,
                    ordinal=ordinal,
                    step=plan_step,
                )
            return None

    def prepare(
        self,
        run_id: str,
        selection: PlannedStepSelection,
    ) -> PreparationResult:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if run.cancel_requested:
                self._cancel_run(session, run, now=now)
                return PreparationResult(outcome="cancelled", tool_call_id="")

            steps = ActionStepRepository(session)
            step_key = _tool_step_key(selection.revision, selection.ordinal)
            step = steps.latest_for_key(run_id, step_key)
            if step is None or step.status in {"failed", "cancelled"}:
                step = ActionStepModel(
                    id=str(uuid4()),
                    run_id=run_id,
                    step_key=step_key,
                    status="running",
                    attempt_no=steps.next_attempt_no(run_id, step_key),
                    started_at=now,
                    completed_at=None,
                    error_code=None,
                    metadata_json=json.dumps(
                        {
                            "revision": selection.revision,
                            "ordinal": selection.ordinal,
                            "objective": selection.step.objective,
                            "success_criteria": selection.step.success_criteria,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                )
                steps.add(step)
                session.flush()

            calls = ToolCallRepository(session)
            call = calls.for_step(step.id)
            if call is None:
                contract = self.registry.require(selection.step.tool_name)
                validated = self.registry.validate_input(
                    selection.step.tool_name,
                    selection.step.arguments,
                )
                arguments = cast(
                    dict[str, object],
                    validated.model_dump(mode="json", exclude_unset=True),
                )
                args_json = _canonical_json(arguments)
                args_hash = hashlib.sha256(args_json.encode("utf-8")).hexdigest()
                call = ToolCallModel(
                    id=str(uuid4()),
                    run_id=run_id,
                    step_id=step.id,
                    workspace_id=run.workspace_id,
                    tool_name=selection.step.tool_name,
                    risk=contract.risk.value,
                    args_json=args_json,
                    args_hash=args_hash,
                    idempotency_key=_idempotency_key(run_id, step.id, args_hash),
                    status="pending",
                    attempt_no=1,
                    policy_decision=None,
                    policy_reason=None,
                    result_json=None,
                    result_ref=None,
                    error_code=None,
                    created_at=now,
                    started_at=None,
                    completed_at=None,
                    updated_at=now,
                )
                calls.add(call)
                session.flush()

            approval = ActionApprovalRepository(session).for_tool_call(call.id)
            approval_granted = False
            if approval is not None and approval.status == "resolved":
                if approval.decision == "reject":
                    call.status = "rejected"
                    call.completed_at = call.completed_at or now
                    call.updated_at = now
                    step.status = "failed"
                    step.completed_at = now
                    step.error_code = "ACTION_APPROVAL_REJECTED"
                    run.current_step = step_key
                    run.updated_at = now
                    session.commit()
                    return PreparationResult(
                        outcome="rejected",
                        tool_call_id=call.id,
                        approval_id=approval.id,
                        error_code="ACTION_APPROVAL_REJECTED",
                    )
                approval_granted = approval.decision in {"approve", "edit"}
                if approval.resolved_args_json:
                    call.args_json = approval.resolved_args_json
                    call.args_hash = hashlib.sha256(call.args_json.encode("utf-8")).hexdigest()
                    call.idempotency_key = _idempotency_key(run_id, step.id, call.args_hash)

            arguments = _json_object(call.args_json)
            context = self._context(
                session=session,
                run=run,
                tool_call_id=call.id,
                approval_granted=approval_granted,
            )
            _, policy = self.execution.prepare(call.tool_name, arguments, context)
            call.policy_decision = policy.decision.value
            call.policy_reason = policy.reason
            call.updated_at = now

            if policy.decision == ToolPolicyDecision.DENY:
                call.status = "denied"
                call.error_code = "TOOL_POLICY_DENIED"
                call.completed_at = now
                step.status = "failed"
                step.error_code = "TOOL_POLICY_DENIED"
                step.completed_at = now
                run.current_step = step_key
                run.updated_at = now
                session.commit()
                record_event(
                    "action.policy.denied",
                    component="action",
                    status="failed",
                    error_code="TOOL_POLICY_DENIED",
                    workspace_id=run.workspace_id,
                    operation_id=run.id,
                    attributes={"tool_name": call.tool_name, "risk": call.risk},
                )
                return PreparationResult(
                    outcome="denied",
                    tool_call_id=call.id,
                    error_code="TOOL_POLICY_DENIED",
                )

            if policy.decision == ToolPolicyDecision.APPROVAL_REQUIRED:
                if approval is None:
                    approval = ActionApprovalModel(
                        id=str(uuid4()),
                        run_id=run.id,
                        tool_call_id=call.id,
                        workspace_id=run.workspace_id,
                        status="pending",
                        decision=None,
                        risk=call.risk,
                        reason=selection.step.reason,
                        affected_resource=_affected_resource(call.tool_name, arguments),
                        requested_args_json=call.args_json,
                        resolved_args_json=None,
                        requested_at=now,
                        decided_at=None,
                    )
                    ActionApprovalRepository(session).add(approval)
                call.status = "waiting_approval"
                step.status = "waiting_approval"
                run.status = "waiting_approval"
                run.current_step = f"waiting_approval:{approval.id}"
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                session.commit()
                record_event(
                    "action.approval.requested",
                    component="action",
                    workspace_id=run.workspace_id,
                    operation_id=run.id,
                    attributes={
                        "approval_id": approval.id,
                        "tool_call_id": call.id,
                        "tool_name": call.tool_name,
                        "risk": call.risk,
                    },
                )
                return PreparationResult(
                    outcome="waiting_approval",
                    tool_call_id=call.id,
                    approval_id=approval.id,
                )

            call.status = "pending"
            call.error_code = None
            step.status = "running"
            run.current_step = step_key
            run.updated_at = now
            session.commit()
            record_event(
                "action.policy.allowed",
                component="action",
                workspace_id=run.workspace_id,
                operation_id=run.id,
                attributes={"tool_name": call.tool_name, "risk": call.risk},
            )
            return PreparationResult(outcome="ready", tool_call_id=call.id)

    async def execute(self, tool_call_id: str) -> ToolExecutionResult:
        with self.storage.session() as session:
            call = ToolCallRepository(session).get(tool_call_id)
            if call is None:
                raise ApiError(
                    code="ACTION_TOOL_CALL_NOT_FOUND",
                    message="The action tool call does not exist.",
                    status_code=404,
                )
            run = self._require_run(session, call.run_id)
            step = None if call.step_id is None else session.get(ActionStepModel, call.step_id)
            if step is None:
                raise ApiError(
                    code="ACTION_STEP_NOT_FOUND",
                    message="The tool call is not attached to a durable action step.",
                    status_code=409,
                )
            if call.status == "completed" and call.result_json:
                self.registry.validate_output(call.tool_name, _json_object(call.result_json))
                return ToolExecutionResult(
                    tool_call_id=call.id,
                    result_ref=call.result_ref,
                    recovered=True,
                    attempt_no=call.attempt_no,
                )
            if call.status == "failed" and call.attempt_no >= MAX_TOOL_ATTEMPTS:
                raise ApiError(
                    code=call.error_code or "TOOL_EXECUTION_FAILED",
                    message="The durable tool retry budget has already been exhausted.",
                    status_code=502,
                    details={"tool_name": call.tool_name, "tool_call_id": call.id},
                )
            contract = self.registry.require(call.tool_name)
            if call.status == "running" and contract.idempotency == ToolIdempotencyMode.NONE:
                now = utc_now()
                call.status = "failed"
                call.error_code = "TOOL_INTERRUPTED_NON_IDEMPOTENT"
                call.completed_at = now
                call.updated_at = now
                step.status = "failed"
                step.error_code = "TOOL_INTERRUPTED_NON_IDEMPOTENT"
                step.completed_at = now
                run.updated_at = now
                session.commit()
                raise ApiError(
                    code="TOOL_INTERRUPTED_NON_IDEMPOTENT",
                    message="An interrupted non-idempotent tool call will not be executed again.",
                    status_code=409,
                    details={"tool_name": call.tool_name, "tool_call_id": call.id},
                )
            if run.cancel_requested:
                self._cancel_run(session, run, now=utc_now())
                session.commit()
                raise ApiError(
                    code="ACTION_RUN_CANCELLED",
                    message="The action run was cancelled before tool execution.",
                    status_code=409,
                )

            recovered = self._recover_committed_side_effect(session, call)
            if recovered is not None:
                result_ref = self.verifier.verify(
                    tool_name=call.tool_name,
                    output=recovered,
                    session=session,
                    workspace_id=run.workspace_id,
                    app_paths=self.app_paths,
                )
                self._complete_call(session, run, step, call, recovered, result_ref=result_ref)
                session.commit()
                record_event(
                    "action.tool.recovered",
                    component="action",
                    workspace_id=run.workspace_id,
                    operation_id=run.id,
                    attributes={"tool_name": call.tool_name, "tool_call_id": call.id},
                )
                return ToolExecutionResult(
                    tool_call_id=call.id,
                    result_ref=result_ref,
                    recovered=True,
                    attempt_no=call.attempt_no,
                )

            approval = ActionApprovalRepository(session).for_tool_call(call.id)
            approval_granted = bool(
                approval is not None
                and approval.status == "resolved"
                and approval.decision in {"approve", "edit"}
            )
            arguments = _json_object(call.args_json)
            context = self._context(
                session=session,
                run=run,
                tool_call_id=call.id,
                approval_granted=approval_granted,
            )
            last_error: ApiError | None = None
            while call.attempt_no <= MAX_TOOL_ATTEMPTS:
                now = utc_now()
                call.status = "running"
                call.started_at = call.started_at or now
                call.updated_at = now
                step.status = "running"
                run.current_step = step.step_key
                run.updated_at = now
                session.commit()
                record_event(
                    "action.tool.started",
                    component="action",
                    workspace_id=run.workspace_id,
                    operation_id=run.id,
                    attributes={
                        "tool_name": call.tool_name,
                        "tool_call_id": call.id,
                        "attempt_no": call.attempt_no,
                        "args_hash": call.args_hash,
                    },
                )
                try:
                    output = await self.execution.execute(call.tool_name, arguments, context)
                    result_ref = self.verifier.verify(
                        tool_name=call.tool_name,
                        output=output,
                        session=session,
                        workspace_id=run.workspace_id,
                        app_paths=self.app_paths,
                    )
                    self._complete_call(
                        session,
                        run,
                        step,
                        call,
                        output,
                        result_ref=result_ref,
                    )
                    session.commit()
                    record_event(
                        "action.tool.completed",
                        component="action",
                        workspace_id=run.workspace_id,
                        operation_id=run.id,
                        attributes={
                            "tool_name": call.tool_name,
                            "tool_call_id": call.id,
                            "attempt_no": call.attempt_no,
                            "result_ref": result_ref,
                        },
                    )
                    return ToolExecutionResult(
                        tool_call_id=call.id,
                        result_ref=result_ref,
                        recovered=False,
                        attempt_no=call.attempt_no,
                    )
                except ApiError as error:
                    last_error = error
                    session.refresh(run)
                    refreshed_run = run
                    if refreshed_run.cancel_requested:
                        self._cancel_run(session, refreshed_run, now=utc_now())
                        session.commit()
                        raise ApiError(
                            code="ACTION_RUN_CANCELLED",
                            message="The action run was cancelled before a tool retry.",
                            status_code=409,
                        ) from error
                    recover_after_error = self._recover_committed_side_effect(session, call)
                    if recover_after_error is not None:
                        result_ref = self.verifier.verify(
                            tool_name=call.tool_name,
                            output=recover_after_error,
                            session=session,
                            workspace_id=run.workspace_id,
                            app_paths=self.app_paths,
                        )
                        self._complete_call(
                            session,
                            run,
                            step,
                            call,
                            recover_after_error,
                            result_ref=result_ref,
                        )
                        session.commit()
                        return ToolExecutionResult(
                            tool_call_id=call.id,
                            result_ref=result_ref,
                            recovered=True,
                            attempt_no=call.attempt_no,
                        )
                    if not _retryable(error) or contract.idempotency == ToolIdempotencyMode.NONE:
                        break
                    if call.attempt_no >= MAX_TOOL_ATTEMPTS:
                        break
                    call.attempt_no += 1
                    call.updated_at = utc_now()
                    session.commit()
                    record_event(
                        "action.tool.retry",
                        component="action",
                        status="degraded",
                        error_code=error.code,
                        retryable=True,
                        workspace_id=run.workspace_id,
                        operation_id=run.id,
                        attributes={
                            "tool_name": call.tool_name,
                            "tool_call_id": call.id,
                            "next_attempt_no": call.attempt_no,
                        },
                    )

            error_code = "TOOL_EXECUTION_FAILED" if last_error is None else last_error.code
            now = utc_now()
            call.status = "failed"
            call.error_code = error_code
            call.completed_at = now
            call.updated_at = now
            step.status = "failed"
            step.error_code = error_code
            step.completed_at = now
            run.current_step = step.step_key
            run.updated_at = now
            session.commit()
            record_event(
                "action.tool.failed",
                component="action",
                status="failed",
                error_code=error_code,
                workspace_id=run.workspace_id,
                operation_id=run.id,
                attributes={"tool_name": call.tool_name, "tool_call_id": call.id},
            )
            raise ApiError(
                code=error_code,
                message="Action tool execution failed after bounded retry.",
                status_code=502,
                details={"tool_name": call.tool_name, "tool_call_id": call.id},
            )

    def complete_run(self, run_id: str) -> None:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if run.cancel_requested:
                self._cancel_run(session, run, now=now)
            else:
                run.status = "completed"
                run.current_step = "completed"
                run.error_code = None
                run.completed_at = now
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
            session.commit()

    def fail_run(self, run_id: str, error_code: str) -> bool:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if run.status in {"completed", "cancelled"}:
                return run.status == "cancelled"
            if run.cancel_requested:
                self._cancel_run(session, run, now=now)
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

    def _context(
        self,
        *,
        session: Session,
        run: ActionRunModel,
        tool_call_id: str,
        approval_granted: bool,
    ) -> ToolInvocationContext:
        search_backend = RetrievalWorkspaceSearchBackend(
            RetrievalService(
                session,
                embedder=ModelGatewayQueryEmbedder(session, self.model_runtime),
                vector_index=self.vector_index,
            )
        )
        permissions = {WORKSPACE_READ, ARTIFACT_WRITE, TASK_WRITE}
        for descriptor in self.registry.list_descriptors():
            permissions.update(descriptor.permissions)
        return ToolInvocationContext(
            session=session,
            workspace_id=run.workspace_id,
            app_paths=self.app_paths,
            granted_permissions=frozenset(permissions),
            approval_granted=approval_granted,
            search_backend=search_backend,
            action_run_id=run.id,
            tool_call_id=tool_call_id,
        )

    def _recover_committed_side_effect(
        self,
        session: Session,
        call: ToolCallModel,
    ) -> BaseModel | None:
        if call.tool_name in {"artifact.create", "artifact.write"}:
            artifact_repo = ArtifactRepository(session)
            version = artifact_repo.version_for_tool_call(call.id)
            if version is None and call.tool_name == "artifact.create":
                adopted = self._adopt_orphan_artifact_create(session, call)
                if adopted is not None:
                    return adopted
            if version is None:
                return None
            artifact = session.get(ArtifactModel, version.artifact_id)
            if artifact is None or artifact.workspace_id != call.workspace_id:
                return None
            return ArtifactOutput(
                artifact_id=artifact.id,
                workspace_id=artifact.workspace_id,
                title=artifact.title,
                relative_path=artifact.relative_path,
                media_type=artifact.media_type,
                version=version.version,
                content_hash=version.content_hash,
                byte_size=version.byte_size,
                updated_at=artifact.updated_at,
            )
        if call.tool_name == "task.create":
            task = TaskRepository(session).get_for_workspace(call.id, call.workspace_id)
            return None if task is None else _task_output(task)
        if call.tool_name == "task.update":
            args = _json_object(call.args_json)
            task_id = args.get("task_id")
            if not isinstance(task_id, str):
                return None
            task = TaskRepository(session).get_for_workspace(task_id, call.workspace_id)
            if task is None or not _task_matches_arguments(task, args):
                return None
            return _task_output(task)
        return None

    def _adopt_orphan_artifact_create(
        self,
        session: Session,
        call: ToolCallModel,
    ) -> ArtifactOutput | None:
        arguments = _json_object(call.args_json)
        title = arguments.get("title")
        relative_path = arguments.get("relative_path")
        content = arguments.get("content", "")
        media_type = arguments.get("media_type", "text/markdown")
        if not all(isinstance(item, str) for item in (title, relative_path, content, media_type)):
            return None
        assert isinstance(title, str)
        assert isinstance(relative_path, str)
        assert isinstance(content, str)
        assert isinstance(media_type, str)

        resolved = WorkspaceSandbox(self.app_paths).resolve(
            call.workspace_id,
            relative_path,
            create_parent=True,
        )
        expected = content.encode("utf-8")
        if not resolved.absolute_path.is_file():
            return None
        observed = resolved.absolute_path.read_bytes()
        if observed != expected:
            return None

        repository = ArtifactRepository(session)
        existing = repository.find_by_path(call.workspace_id, resolved.relative_path)
        if existing is not None and existing.id != call.id:
            return None
        now = utc_now()
        artifact = existing
        if artifact is None:
            artifact = ArtifactModel(
                id=call.id,
                workspace_id=call.workspace_id,
                title=title.strip(),
                relative_path=resolved.relative_path,
                media_type=media_type,
                current_version=1,
                created_by_action_run_id=call.run_id,
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
            repository.add(artifact)
            session.flush()
        version = ArtifactVersionModel(
            id=str(uuid4()),
            artifact_id=artifact.id,
            version=1,
            content_hash=hashlib.sha256(expected).hexdigest(),
            byte_size=len(expected),
            created_by_tool_call_id=call.id,
            created_at=now,
        )
        repository.add_version(version)
        artifact.current_version = 1
        artifact.updated_at = now
        session.flush()
        return ArtifactOutput(
            artifact_id=artifact.id,
            workspace_id=artifact.workspace_id,
            title=artifact.title,
            relative_path=artifact.relative_path,
            media_type=artifact.media_type,
            version=version.version,
            content_hash=version.content_hash,
            byte_size=version.byte_size,
            updated_at=artifact.updated_at,
        )

    @staticmethod
    def _complete_call(
        session: Session,
        run: ActionRunModel,
        step: ActionStepModel,
        call: ToolCallModel,
        output: BaseModel,
        *,
        result_ref: str | None,
    ) -> None:
        del session
        now = utc_now()
        call.status = "completed"
        call.result_json = _canonical_json(cast(dict[str, object], output.model_dump(mode="json")))
        call.result_ref = result_ref
        call.error_code = None
        call.completed_at = now
        call.updated_at = now
        step.status = "completed"
        step.error_code = None
        step.completed_at = now
        run.current_step = f"completed:{step.step_key}"
        run.updated_at = now

    @staticmethod
    def _cancel_run(session: Session, run: ActionRunModel, *, now: datetime) -> None:
        ActionRunRepository(session).cancel_unfinished_children(run.id, now=now)
        run.status = "cancelled"
        run.current_step = "cancelled"
        run.completed_at = now
        run.error_code = None
        run.lock_owner = None
        run.locked_at = None
        run.updated_at = now

    @staticmethod
    def _require_run(session: Session, run_id: str) -> ActionRunModel:
        run = ActionRunRepository(session).get(run_id)
        if run is None:
            raise ApiError(
                code="ACTION_RUN_NOT_FOUND",
                message="The action run does not exist.",
                status_code=404,
            )
        return run


def _tool_step_key(revision: int, ordinal: int) -> str:
    return f"tool:r{revision}:{ordinal}"


def _canonical_json(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_object(raw: str) -> dict[str, Any]:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RuntimeError("Persisted tool JSON must be an object.")
    return {str(key): value for key, value in parsed.items()}


def _idempotency_key(run_id: str, step_id: str, args_hash: str) -> str:
    return f"action:{run_id}:{step_id}:{args_hash[:24]}"


def _affected_resource(tool_name: str, arguments: dict[str, Any]) -> str | None:
    if tool_name == "artifact.create":
        value = arguments.get("relative_path")
    elif tool_name == "artifact.write":
        value = arguments.get("artifact_id")
    elif tool_name == "task.create":
        value = arguments.get("title")
    elif tool_name == "task.update":
        value = arguments.get("task_id")
    else:
        return None
    return None if value is None else str(value)[:700]


def _retryable(error: ApiError) -> bool:
    if error.code in {"TOOL_TIMEOUT", "TOOL_RUNTIME_UNAVAILABLE"}:
        return True
    details = error.details or {}
    return bool(details.get("retryable"))


def _task_output(task: TaskModel) -> TaskOutput:
    return TaskOutput(
        task_id=task.id,
        workspace_id=task.workspace_id,
        title=task.title,
        description=task.description,
        status=task.status,
        due_at=task.due_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


def _task_matches_arguments(task: TaskModel, arguments: dict[str, Any]) -> bool:
    checks: dict[str, object] = {
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "due_at": None if task.due_at is None else task.due_at.isoformat(),
    }
    for key, actual in checks.items():
        if key not in arguments:
            continue
        expected = arguments[key]
        if key == "due_at" and expected is not None:
            expected = str(expected)
        if expected != actual:
            return False
    return True

from __future__ import annotations

import hashlib
import json
from typing import Any, cast
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.action.registry import ToolRegistry
from nexus_core.action.repository import (
    ActionApprovalRepository,
    ActionRunRepository,
    ActionStepRepository,
    ToolCallRepository,
)
from nexus_core.action.schemas import (
    ActionApprovalRead,
    ActionRunCreate,
    ActionRunDetailRead,
    ActionRunRead,
    ActionRunStatus,
    ActionStepRead,
    ActionStepStatus,
    ApprovalDecision,
    ApprovalResolveInput,
    ApprovalStatus,
    PersistedActionPlan,
    ToolCallRead,
    ToolCallStatus,
    ToolPolicyDecision,
    ToolRisk,
)
from nexus_core.errors import ApiError
from nexus_core.storage.models import (
    ActionApprovalModel,
    ActionRunModel,
    ActionStepModel,
    ModelProfileModel,
    ToolCallModel,
    WorkspaceModel,
    utc_now,
)

_TERMINAL = {"completed", "failed", "cancelled"}


class ActionService:
    """Durable ActionGraph lifecycle and HITL control contract for S9."""

    def __init__(self, session: Session, *, registry: ToolRegistry | None = None) -> None:
        self.session = session
        self.registry = registry
        self.runs = ActionRunRepository(session)

    def create_run(self, payload: ActionRunCreate) -> ActionRunRead:
        self._require_workspace(payload.workspace_id)
        if payload.generation_model_id is not None:
            self._require_structured_generation_model(payload.generation_model_id)
        now = utc_now()
        run = ActionRunModel(
            id=str(uuid4()),
            workspace_id=payload.workspace_id,
            goal=payload.goal.strip(),
            status="pending",
            current_step=None,
            generation_model_id=payload.generation_model_id,
            plan_json=None,
            cancel_requested=False,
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
        return self._run_read(run)

    def get_run(self, run_id: str, *, workspace_id: str | None = None) -> ActionRunRead:
        return self._run_read(self._require_run(run_id, workspace_id=workspace_id))

    def list_runs(self, workspace_id: str, *, limit: int = 50) -> list[ActionRunRead]:
        self._require_workspace(workspace_id)
        return [
            self._run_read(run) for run in self.runs.list_for_workspace(workspace_id, limit=limit)
        ]

    def get_detail(self, run_id: str, *, workspace_id: str | None = None) -> ActionRunDetailRead:
        run = self._require_run(run_id, workspace_id=workspace_id)
        steps = ActionStepRepository(self.session).list_for_run(run.id)
        calls = ToolCallRepository(self.session).list_for_run(run.id)
        approvals = ActionApprovalRepository(self.session).list_for_run(run.id)
        return ActionRunDetailRead(
            run=self._run_read(run),
            steps=[self._step_read(item) for item in steps],
            tool_calls=[self._tool_call_read(item) for item in calls],
            approvals=[self._approval_read(item) for item in approvals],
        )

    def request_cancel(self, run_id: str, *, workspace_id: str | None = None) -> ActionRunRead:
        run = self._require_run(run_id, workspace_id=workspace_id)
        if run.status == "cancelled":
            return self._run_read(run)
        if run.status in {"completed", "failed"}:
            raise ApiError(
                code="ACTION_RUN_TERMINAL",
                message="The action run is already terminal.",
                status_code=409,
            )
        now = utc_now()
        run.cancel_requested = True
        run.updated_at = now
        if run.status in {"pending", "waiting_approval"}:
            self.runs.cancel_unfinished_children(run.id, now=now)
            run.status = "cancelled"
            run.current_step = "cancelled"
            run.completed_at = now
            run.lock_owner = None
            run.locked_at = None
            run.error_code = None
        self.session.commit()
        return self._run_read(run)

    def resolve_approval(
        self,
        approval_id: str,
        payload: ApprovalResolveInput,
        *,
        workspace_id: str | None = None,
    ) -> ActionApprovalRead:
        approvals = ActionApprovalRepository(self.session)
        approval = approvals.get(approval_id)
        if approval is None or (workspace_id is not None and approval.workspace_id != workspace_id):
            raise ApiError(
                code="ACTION_APPROVAL_NOT_FOUND",
                message="The action approval does not exist in this workspace.",
                status_code=404,
            )
        if approval.status != "pending":
            raise ApiError(
                code="ACTION_APPROVAL_RESOLVED",
                message="This approval has already been resolved.",
                status_code=409,
            )
        run = self._require_run(approval.run_id, workspace_id=approval.workspace_id)
        if run.cancel_requested or run.status == "cancelled":
            raise ApiError(
                code="ACTION_RUN_CANCELLED",
                message="A cancelled action run cannot accept approval decisions.",
                status_code=409,
            )
        if run.status != "waiting_approval":
            raise ApiError(
                code="ACTION_RUN_NOT_WAITING_APPROVAL",
                message="The action run is not waiting for approval.",
                status_code=409,
            )

        tool_call = ToolCallRepository(self.session).get(approval.tool_call_id)
        if tool_call is None or tool_call.run_id != run.id:
            raise ApiError(
                code="ACTION_TOOL_CALL_NOT_FOUND",
                message="The approval tool call no longer exists.",
                status_code=409,
            )
        requested = _json_object(approval.requested_args_json)
        resolved: dict[str, object]
        if payload.decision == "edit":
            if payload.arguments is None:
                raise ApiError(
                    code="ACTION_APPROVAL_EDIT_ARGUMENTS_REQUIRED",
                    message="Edited approval requires replacement tool arguments.",
                    status_code=422,
                )
            if self.registry is None:
                raise RuntimeError("Approval edits require the Action tool registry.")
            validated = self.registry.validate_input(tool_call.tool_name, payload.arguments)
            resolved = cast(
                dict[str, object], validated.model_dump(mode="json", exclude_unset=True)
            )
            args_json = _canonical_json(resolved)
            args_hash = hashlib.sha256(args_json.encode("utf-8")).hexdigest()
            tool_call.args_json = args_json
            tool_call.args_hash = args_hash
            tool_call.idempotency_key = _idempotency_key(
                run_id=run.id,
                step_id=tool_call.step_id or tool_call.id,
                args_hash=args_hash,
            )
        elif payload.decision == "approve":
            if payload.arguments is not None:
                raise ApiError(
                    code="ACTION_APPROVAL_ARGUMENTS_UNEXPECTED",
                    message="Approve does not accept edited arguments; use the edit decision.",
                    status_code=422,
                )
            resolved = requested
        else:
            if payload.arguments is not None:
                raise ApiError(
                    code="ACTION_APPROVAL_ARGUMENTS_UNEXPECTED",
                    message="Reject does not accept replacement arguments.",
                    status_code=422,
                )
            resolved = requested

        now = utc_now()
        approval.status = "resolved"
        approval.decision = payload.decision
        approval.resolved_args_json = _canonical_json(resolved)
        approval.decided_at = now
        tool_call.updated_at = now
        if payload.decision == "reject":
            tool_call.status = "rejected"
            tool_call.completed_at = now
        run.status = "pending"
        run.current_step = f"approval.resolved:{approval.id}"
        run.lock_owner = None
        run.locked_at = None
        run.updated_at = now
        self.session.commit()
        return self._approval_read(approval)

    def _require_run(self, run_id: str, *, workspace_id: str | None) -> ActionRunModel:
        run = self.runs.get(run_id)
        if run is None or (workspace_id is not None and run.workspace_id != workspace_id):
            raise ApiError(
                code="ACTION_RUN_NOT_FOUND",
                message="The action run does not exist in this workspace.",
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
                message="The selected ActionGraph model must support structured generation.",
                status_code=409,
            )
        return model

    @staticmethod
    def _run_read(run: ActionRunModel) -> ActionRunRead:
        plan = None if not run.plan_json else PersistedActionPlan.model_validate_json(run.plan_json)
        return ActionRunRead(
            id=run.id,
            workspace_id=run.workspace_id,
            goal=run.goal,
            status=cast(ActionRunStatus, run.status),
            current_step=run.current_step,
            generation_model_id=run.generation_model_id,
            plan=plan,
            cancel_requested=run.cancel_requested,
            error_code=run.error_code,
            created_at=run.created_at,
            started_at=run.started_at,
            updated_at=run.updated_at,
            completed_at=run.completed_at,
        )

    @staticmethod
    def _step_read(step: ActionStepModel) -> ActionStepRead:
        metadata = None if not step.metadata_json else _json_object(step.metadata_json)
        return ActionStepRead(
            id=step.id,
            run_id=step.run_id,
            step_key=step.step_key,
            status=cast(ActionStepStatus, step.status),
            attempt_no=step.attempt_no,
            started_at=step.started_at,
            completed_at=step.completed_at,
            error_code=step.error_code,
            metadata=metadata,
        )

    @staticmethod
    def _tool_call_read(call: ToolCallModel) -> ToolCallRead:
        result = None if not call.result_json else _json_object(call.result_json)
        decision = (
            None if call.policy_decision is None else cast(ToolPolicyDecision, call.policy_decision)
        )
        return ToolCallRead(
            id=call.id,
            run_id=call.run_id,
            step_id=call.step_id,
            workspace_id=call.workspace_id,
            tool_name=call.tool_name,
            risk=ToolRisk(call.risk),
            arguments=_json_object(call.args_json),
            args_hash=call.args_hash,
            idempotency_key=call.idempotency_key,
            status=cast(ToolCallStatus, call.status),
            attempt_no=call.attempt_no,
            policy_decision=decision,
            policy_reason=call.policy_reason,
            result=result,
            result_ref=call.result_ref,
            error_code=call.error_code,
            created_at=call.created_at,
            started_at=call.started_at,
            completed_at=call.completed_at,
            updated_at=call.updated_at,
        )

    @staticmethod
    def _approval_read(approval: ActionApprovalModel) -> ActionApprovalRead:
        decision = None if approval.decision is None else cast(ApprovalDecision, approval.decision)
        return ActionApprovalRead(
            id=approval.id,
            run_id=approval.run_id,
            tool_call_id=approval.tool_call_id,
            workspace_id=approval.workspace_id,
            status=cast(ApprovalStatus, approval.status),
            decision=decision,
            risk=ToolRisk(approval.risk),
            reason=approval.reason,
            affected_resource=approval.affected_resource,
            requested_arguments=_json_object(approval.requested_args_json),
            resolved_arguments=(
                None
                if approval.resolved_args_json is None
                else _json_object(approval.resolved_args_json)
            ),
            requested_at=approval.requested_at,
            decided_at=approval.decided_at,
        )


def _canonical_json(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_object(raw: str) -> dict[str, Any]:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RuntimeError("Persisted ActionGraph JSON object is invalid.")
    return {str(key): value for key, value in parsed.items()}


def _idempotency_key(*, run_id: str, step_id: str, args_hash: str) -> str:
    return f"action:{run_id}:{step_id}:{args_hash[:24]}"

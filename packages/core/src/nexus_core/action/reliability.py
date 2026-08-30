from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select

from nexus_core.errors import ApiError
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ActionApprovalModel,
    ActionRunModel,
    ActionStepModel,
    ArtifactModel,
    ArtifactVersionModel,
    TaskModel,
    ToolCallModel,
)

_TERMINAL_RUN_STATUSES = {"completed", "failed", "cancelled"}
_UNFINISHED_STEP_STATUSES = {"pending", "running", "waiting_approval"}
_UNFINISHED_CALL_STATUSES = {"pending", "running", "waiting_approval"}
_HIGH_RISK = {"write", "destructive", "external"}
_APPROVED_DECISIONS = {"approve", "edit"}
_MAX_TOOL_ATTEMPTS = 2
_MAX_PLAN_REVISION = 1


class GoldenActionExpectation(BaseModel):
    """Deterministic acceptance contract for one persisted ActionGraph run."""

    case_id: str = Field(min_length=1, max_length=120)
    expected_status: str
    expected_current_step: str | None = None
    min_tool_call_count: int = Field(default=0, ge=0)
    require_read_without_approval: bool = False
    require_approved_side_effect: bool = False
    require_rejected_approval: bool = False
    require_edited_approval: bool = False
    require_mcp_approved_call: bool = False
    require_cancel_strict: bool = False
    require_no_duplicate_side_effects: bool = True
    require_workspace_integrity: bool = True
    max_plan_revision: int = Field(default=_MAX_PLAN_REVISION, ge=0, le=1)
    max_tool_attempt_no: int = Field(default=_MAX_TOOL_ATTEMPTS, ge=1, le=2)


@dataclass(frozen=True, slots=True)
class ActionIntegrityReport:
    run_id: str
    passed: bool
    violations: tuple[str, ...]
    tool_call_count: int
    approval_count: int
    completed_side_effect_count: int
    mcp_call_count: int
    max_tool_attempt_no: int
    plan_revision: int | None


@dataclass(frozen=True, slots=True)
class GoldenActionEvaluation:
    case_id: str
    run_id: str
    passed: bool
    violations: tuple[str, ...]


class ActionReliabilityInspector:
    """Inspect persisted ActionGraph state without calling models or tools."""

    def __init__(self, *, storage: StorageRuntime) -> None:
        self.storage = storage

    def inspect(self, run_id: str) -> ActionIntegrityReport:
        with self.storage.session() as session:
            run = session.get(ActionRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="ACTION_RUN_NOT_FOUND",
                    message="The action run does not exist.",
                    status_code=404,
                )

            steps = list(
                session.scalars(select(ActionStepModel).where(ActionStepModel.run_id == run_id))
            )
            calls = list(
                session.scalars(select(ToolCallModel).where(ToolCallModel.run_id == run_id))
            )
            approvals = list(
                session.scalars(
                    select(ActionApprovalModel).where(ActionApprovalModel.run_id == run_id)
                )
            )
            artifacts = list(
                session.scalars(
                    select(ArtifactModel).where(ArtifactModel.created_by_action_run_id == run_id)
                )
            )
            tasks = list(
                session.scalars(
                    select(TaskModel).where(TaskModel.created_by_action_run_id == run_id)
                )
            )
            call_ids = {call.id for call in calls}
            versions: list[ArtifactVersionModel] = []
            if call_ids:
                versions = list(
                    session.scalars(
                        select(ArtifactVersionModel).where(
                            ArtifactVersionModel.created_by_tool_call_id.in_(call_ids)
                        )
                    )
                )

            violations: list[str] = []
            plan_revision = self._plan_revision(run, violations)
            self._check_run_state(run, steps, calls, approvals, violations)
            self._check_scope(run, steps, calls, approvals, artifacts, tasks, versions, violations)
            self._check_tool_calls(run, calls, approvals, violations)
            self._check_approvals(run, calls, approvals, violations)
            self._check_duplicate_side_effects(calls, violations)

            completed_side_effect_count = sum(
                call.status == "completed" and call.risk in _HIGH_RISK for call in calls
            )
            max_attempt_no = max((call.attempt_no for call in calls), default=0)
            mcp_call_count = sum(call.tool_name.startswith("mcp.") for call in calls)

            return ActionIntegrityReport(
                run_id=run_id,
                passed=not violations,
                violations=tuple(dict.fromkeys(violations)),
                tool_call_count=len(calls),
                approval_count=len(approvals),
                completed_side_effect_count=completed_side_effect_count,
                mcp_call_count=mcp_call_count,
                max_tool_attempt_no=max_attempt_no,
                plan_revision=plan_revision,
            )

    @staticmethod
    def _plan_revision(run: ActionRunModel, violations: list[str]) -> int | None:
        if not run.plan_json:
            return None
        try:
            payload = json.loads(run.plan_json)
        except json.JSONDecodeError:
            violations.append("persisted action plan is invalid JSON")
            return None
        if not isinstance(payload, dict):
            violations.append("persisted action plan is not an object")
            return None
        revision = payload.get("revision")
        if not isinstance(revision, int):
            violations.append("persisted action plan has no integer revision")
            return None
        if revision > _MAX_PLAN_REVISION:
            violations.append(f"action plan revision exceeds bounded replan limit: {revision}")
        return revision

    @staticmethod
    def _check_run_state(
        run: ActionRunModel,
        steps: list[ActionStepModel],
        calls: list[ToolCallModel],
        approvals: list[ActionApprovalModel],
        violations: list[str],
    ) -> None:
        if run.status in _TERMINAL_RUN_STATUSES:
            if run.completed_at is None:
                violations.append(f"terminal run has no completed_at: {run.status}")
            if run.lock_owner is not None:
                violations.append("terminal run still owns a worker lock")
            if any(step.status in _UNFINISHED_STEP_STATUSES for step in steps):
                violations.append("terminal run retains unfinished action steps")
            if any(call.status in _UNFINISHED_CALL_STATUSES for call in calls):
                violations.append("terminal run retains unfinished tool calls")
            if any(approval.status == "pending" for approval in approvals):
                violations.append("terminal run retains pending approvals")

        if run.status == "completed":
            if run.current_step != "completed":
                violations.append("completed run is not at completed current_step")
            if run.cancel_requested:
                violations.append("completed run retains cancel_requested=true")
            if run.error_code is not None:
                violations.append("completed run retains terminal error_code")

        if run.status == "cancelled":
            if not run.cancel_requested:
                violations.append("cancelled run has no cancel request")
            if run.current_step != "cancelled":
                violations.append("cancelled run is not at cancelled current_step")
            if run.error_code is not None:
                violations.append("cancelled run retains terminal error_code")

        if run.cancel_requested and run.status in {"completed", "failed"}:
            violations.append("cancel-requested run has non-cancelled terminal status")

        pending = [approval for approval in approvals if approval.status == "pending"]
        if run.status == "waiting_approval":
            if len(pending) != 1:
                violations.append("waiting_approval run must have exactly one pending approval")
            if not run.current_step or not run.current_step.startswith("waiting_approval:"):
                violations.append("waiting_approval run has invalid current_step")
            if run.lock_owner is not None:
                violations.append("waiting_approval run still owns a worker lock")
        elif pending:
            violations.append("non-waiting run retains pending approval")

    @staticmethod
    def _check_scope(
        run: ActionRunModel,
        steps: list[ActionStepModel],
        calls: list[ToolCallModel],
        approvals: list[ActionApprovalModel],
        artifacts: list[ArtifactModel],
        tasks: list[TaskModel],
        versions: list[ArtifactVersionModel],
        violations: list[str],
    ) -> None:
        if any(step.run_id != run.id for step in steps):
            violations.append("action step outside run")
        for call in calls:
            if call.run_id != run.id:
                violations.append(f"tool call outside run: {call.id}")
            if call.workspace_id != run.workspace_id:
                violations.append(f"tool call workspace leak: {call.id}")
        for approval in approvals:
            if approval.run_id != run.id:
                violations.append(f"approval outside run: {approval.id}")
            if approval.workspace_id != run.workspace_id:
                violations.append(f"approval workspace leak: {approval.id}")
        for artifact in artifacts:
            if artifact.workspace_id != run.workspace_id:
                violations.append(f"artifact workspace leak: {artifact.id}")
        for task in tasks:
            if task.workspace_id != run.workspace_id:
                violations.append(f"task workspace leak: {task.id}")

        calls_by_id = {call.id: call for call in calls}
        for version in versions:
            if version.created_by_tool_call_id is None:
                continue
            version_call = calls_by_id.get(version.created_by_tool_call_id)
            if version_call is None:
                violations.append(f"artifact version references foreign tool call: {version.id}")

    @staticmethod
    def _check_tool_calls(
        run: ActionRunModel,
        calls: list[ToolCallModel],
        approvals: list[ActionApprovalModel],
        violations: list[str],
    ) -> None:
        approval_by_call = {approval.tool_call_id: approval for approval in approvals}
        for call in calls:
            if call.attempt_no > _MAX_TOOL_ATTEMPTS:
                violations.append(
                    f"tool call attempt exceeds bounded retry limit: {call.id}={call.attempt_no}"
                )
            if call.risk == "read" and call.status == "completed":
                if call.policy_decision != "allow":
                    violations.append(f"completed read tool was not policy-allowed: {call.id}")
                if call.id in approval_by_call:
                    violations.append(f"read tool unexpectedly required approval: {call.id}")
            if call.risk in _HIGH_RISK:
                if call.status == "completed":
                    if call.policy_decision != "allow":
                        violations.append(
                            f"completed high-risk tool was not policy-allowed: {call.id}"
                        )
                    approval = approval_by_call.get(call.id)
                    if approval is None:
                        violations.append(f"unapproved high-risk execution: {call.id}")
                    elif (
                        approval.status != "resolved"
                        or approval.decision not in _APPROVED_DECISIONS
                    ):
                        violations.append(f"high-risk execution lacks approved decision: {call.id}")
                elif call.status in {"waiting_approval", "rejected", "cancelled"}:
                    if call.policy_decision != "approval_required":
                        violations.append(
                            f"non-executed high-risk tool has invalid policy decision: {call.id}"
                        )
                elif call.status == "denied":
                    if call.policy_decision != "deny":
                        violations.append(f"denied high-risk tool was not policy-denied: {call.id}")
                elif call.policy_decision not in {
                    None,
                    "allow",
                    "approval_required",
                    "deny",
                }:
                    violations.append(f"high-risk tool has invalid policy decision: {call.id}")
            if call.status == "completed":
                if call.result_json is None:
                    violations.append(f"completed tool call has no result_json: {call.id}")
                if call.risk in _HIGH_RISK and call.result_ref is None:
                    violations.append(
                        f"completed side-effecting tool call has no result_ref: {call.id}"
                    )
            if call.status == "denied" and call.policy_decision != "deny":
                violations.append(f"denied tool call has non-deny policy result: {call.id}")
            if call.tool_name.startswith("mcp."):
                if call.risk != "external":
                    violations.append(f"MCP tool is not external risk: {call.id}")
                if call.attempt_no > 1:
                    violations.append(
                        f"MCP tool retried despite non-idempotent contract: {call.id}"
                    )
                if call.status == "completed":
                    approval = approval_by_call.get(call.id)
                    if approval is None or approval.decision not in _APPROVED_DECISIONS:
                        violations.append(f"MCP tool completed without approval: {call.id}")
            if call.run_id != run.id:
                violations.append(f"tool call run mismatch: {call.id}")

    @staticmethod
    def _check_approvals(
        run: ActionRunModel,
        calls: list[ToolCallModel],
        approvals: list[ActionApprovalModel],
        violations: list[str],
    ) -> None:
        calls_by_id = {call.id: call for call in calls}
        for approval in approvals:
            call = calls_by_id.get(approval.tool_call_id)
            if call is None:
                violations.append(f"approval references foreign tool call: {approval.id}")
                continue
            if approval.risk != call.risk:
                violations.append(f"approval risk does not match tool call: {approval.id}")
            if approval.risk not in _HIGH_RISK:
                violations.append(f"approval created for non-high-risk tool: {approval.id}")
            if approval.status == "pending":
                if approval.decision is not None or approval.decided_at is not None:
                    violations.append(f"pending approval is already decided: {approval.id}")
                if call.status != "waiting_approval":
                    violations.append(f"pending approval call is not waiting: {approval.id}")
            if approval.status == "resolved":
                if approval.decision is None or approval.decided_at is None:
                    violations.append(f"resolved approval has no decision timestamp: {approval.id}")
                if approval.decision in _APPROVED_DECISIONS and approval.resolved_args_json is None:
                    violations.append(f"approved approval has no resolved arguments: {approval.id}")
            if approval.run_id != run.id:
                violations.append(f"approval run mismatch: {approval.id}")

    @staticmethod
    def _check_duplicate_side_effects(
        calls: list[ToolCallModel],
        violations: list[str],
    ) -> None:
        observed: dict[tuple[str, str], str] = {}
        for call in calls:
            if call.status != "completed" or call.risk not in _HIGH_RISK:
                continue
            key = (call.tool_name, call.args_hash)
            previous = observed.get(key)
            if previous is not None and previous != call.id:
                violations.append(
                    f"duplicate completed side effect: {call.tool_name} args_hash={call.args_hash}"
                )
            observed[key] = call.id


class GoldenActionEvaluator:
    """Apply deterministic G9 expectations to one persisted ActionGraph run."""

    def __init__(self, *, storage: StorageRuntime) -> None:
        self.storage = storage
        self.inspector = ActionReliabilityInspector(storage=storage)

    def evaluate(
        self,
        run_id: str,
        expectation: GoldenActionExpectation,
    ) -> GoldenActionEvaluation:
        integrity = self.inspector.inspect(run_id)
        violations = list(integrity.violations)

        with self.storage.session() as session:
            run = session.get(ActionRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="ACTION_RUN_NOT_FOUND",
                    message="The action run does not exist.",
                    status_code=404,
                )
            calls = list(
                session.scalars(select(ToolCallModel).where(ToolCallModel.run_id == run_id))
            )
            approvals = list(
                session.scalars(
                    select(ActionApprovalModel).where(ActionApprovalModel.run_id == run_id)
                )
            )
            approval_by_call = {approval.tool_call_id: approval for approval in approvals}

            if run.status != expectation.expected_status:
                violations.append(
                    f"status mismatch: expected={expectation.expected_status} actual={run.status}"
                )
            if (
                expectation.expected_current_step is not None
                and run.current_step != expectation.expected_current_step
            ):
                violations.append(
                    "current step mismatch: "
                    f"expected={expectation.expected_current_step} actual={run.current_step}"
                )
            if len(calls) < expectation.min_tool_call_count:
                violations.append(
                    f"tool call count below minimum: {len(calls)}<{expectation.min_tool_call_count}"
                )
            if integrity.plan_revision is not None and (
                integrity.plan_revision > expectation.max_plan_revision
            ):
                violations.append(f"plan revision exceeds expectation: {integrity.plan_revision}")
            if integrity.max_tool_attempt_no > expectation.max_tool_attempt_no:
                violations.append(
                    "tool attempt exceeds expectation: "
                    f"{integrity.max_tool_attempt_no}>{expectation.max_tool_attempt_no}"
                )

            if expectation.require_read_without_approval:
                matching = [
                    call
                    for call in calls
                    if call.risk == "read"
                    and call.status == "completed"
                    and call.policy_decision == "allow"
                    and call.id not in approval_by_call
                ]
                if not matching:
                    violations.append("no completed READ tool executed without approval")

            if expectation.require_approved_side_effect:
                matching = [
                    call
                    for call in calls
                    if call.risk in _HIGH_RISK
                    and call.status == "completed"
                    and self._approved(approval_by_call.get(call.id))
                ]
                if not matching:
                    violations.append("no approved side-effecting tool completed")

            if expectation.require_rejected_approval:
                if not any(
                    approval.status == "resolved" and approval.decision == "reject"
                    for approval in approvals
                ):
                    violations.append("no rejected approval is persisted")
                if integrity.plan_revision != 1:
                    violations.append("rejected approval did not produce bounded revision 1 replan")

            if expectation.require_edited_approval:
                edited = [
                    approval
                    for approval in approvals
                    if approval.status == "resolved" and approval.decision == "edit"
                ]
                if not edited:
                    violations.append("no edited approval is persisted")
                for approval in edited:
                    call = next(
                        (item for item in calls if item.id == approval.tool_call_id),
                        None,
                    )
                    if call is None:
                        continue
                    if approval.resolved_args_json != call.args_json:
                        violations.append(
                            f"edited approval arguments do not match tool call: {approval.id}"
                        )

            if expectation.require_mcp_approved_call:
                matching = [
                    call
                    for call in calls
                    if call.tool_name.startswith("mcp.")
                    and call.status == "completed"
                    and call.risk == "external"
                    and call.attempt_no == 1
                    and self._approved(approval_by_call.get(call.id))
                ]
                if not matching:
                    violations.append("no approved single-attempt MCP tool completed")

            if expectation.require_cancel_strict and (
                run.status != "cancelled" or not run.cancel_requested
            ):
                violations.append("cancel strict case is not durably cancelled")

            if expectation.require_no_duplicate_side_effects and any(
                violation.startswith("duplicate completed side effect")
                for violation in integrity.violations
            ):
                violations.append("golden case rejected duplicate side effect")

            if expectation.require_workspace_integrity and any(
                "workspace leak" in violation or "outside run" in violation
                for violation in integrity.violations
            ):
                violations.append("golden case rejected workspace/run provenance violation")

        return GoldenActionEvaluation(
            case_id=expectation.case_id,
            run_id=run_id,
            passed=not violations,
            violations=tuple(dict.fromkeys(violations)),
        )

    @staticmethod
    def _approved(approval: ActionApprovalModel | None) -> bool:
        return (
            approval is not None
            and approval.status == "resolved"
            and approval.decision in _APPROVED_DECISIONS
        )


def load_golden_action_expectations(path: Path) -> list[GoldenActionExpectation]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Action golden dataset must be a JSON object.")
    cases = payload.get("cases")
    if not isinstance(cases, list):
        raise ValueError("Action golden dataset must contain a cases list.")
    return [GoldenActionExpectation.model_validate(case) for case in cases]

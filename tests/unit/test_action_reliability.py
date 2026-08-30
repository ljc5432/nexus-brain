from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from nexus_core.action.reliability import (
    ActionReliabilityInspector,
    GoldenActionEvaluator,
    load_golden_action_expectations,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ActionApprovalModel,
    ActionRunModel,
    ActionStepModel,
    ToolCallModel,
    WorkspaceModel,
)


def _now() -> datetime:
    return datetime.now(UTC)


def _seed_workspace(storage: StorageRuntime) -> None:
    now = _now()
    with storage.session() as session:
        session.add(
            WorkspaceModel(
                id="workspace-a",
                name="Workspace A",
                name_key="workspace a",
                description=None,
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.commit()


def _seed_completed_write(storage: StorageRuntime, run_id: str) -> None:
    now = _now()
    plan = {
        "revision": 0,
        "plan": {
            "summary": "Create one artifact.",
            "steps": [
                {
                    "objective": "Create artifact",
                    "tool_name": "artifact.create",
                    "arguments": {
                        "title": "Report",
                        "relative_path": "reports/report.md",
                        "content": "ready",
                    },
                    "reason": "Persist requested output.",
                    "success_criteria": "Artifact exists.",
                }
            ],
        },
        "replan_reason": None,
    }
    with storage.session() as session:
        session.add(
            ActionRunModel(
                id=run_id,
                workspace_id="workspace-a",
                goal="Create one report",
                status="completed",
                current_step="completed",
                generation_model_id=None,
                plan_json=json.dumps(plan),
                cancel_requested=False,
                lock_owner=None,
                locked_at=None,
                error_code=None,
                created_at=now,
                started_at=now,
                updated_at=now,
                completed_at=now,
            )
        )
        session.add(
            ActionStepModel(
                id="step-a",
                run_id=run_id,
                step_key="tool:r0:1",
                status="completed",
                attempt_no=1,
                started_at=now,
                completed_at=now,
                error_code=None,
                metadata_json=None,
            )
        )
        session.add(
            ToolCallModel(
                id="call-a",
                run_id=run_id,
                step_id="step-a",
                workspace_id="workspace-a",
                tool_name="artifact.create",
                risk="write",
                args_json=(
                    '{"content":"ready","relative_path":"reports/report.md","title":"Report"}'
                ),
                args_hash="a" * 64,
                idempotency_key="key-a",
                status="completed",
                attempt_no=1,
                policy_decision="allow",
                policy_reason="A verified approval authorizes this non-read tool call.",
                result_json='{"artifact_id":"artifact-a"}',
                result_ref="artifact:artifact-a",
                error_code=None,
                created_at=now,
                started_at=now,
                completed_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            ActionApprovalModel(
                id="approval-a",
                run_id=run_id,
                tool_call_id="call-a",
                workspace_id="workspace-a",
                status="resolved",
                decision="approve",
                risk="write",
                reason="Create the requested report.",
                affected_resource="reports/report.md",
                requested_args_json=(
                    '{"content":"ready","relative_path":"reports/report.md","title":"Report"}'
                ),
                resolved_args_json=(
                    '{"content":"ready","relative_path":"reports/report.md","title":"Report"}'
                ),
                requested_at=now,
                decided_at=now,
            )
        )
        session.commit()


def test_action_reliability_passes_approved_completed_side_effect(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed_workspace(storage)
    _seed_completed_write(storage, "run-a")
    try:
        result = ActionReliabilityInspector(storage=storage).inspect("run-a")
        assert result.passed is True
        assert result.violations == ()
        assert result.completed_side_effect_count == 1
        assert result.max_tool_attempt_no == 1
        assert result.plan_revision == 0
    finally:
        storage.close()


def test_action_reliability_detects_unapproved_high_risk_execution(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed_workspace(storage)
    _seed_completed_write(storage, "run-a")
    try:
        with storage.session() as session:
            approval = session.get(ActionApprovalModel, "approval-a")
            assert approval is not None
            session.delete(approval)
            session.commit()
        result = ActionReliabilityInspector(storage=storage).inspect("run-a")
        assert result.passed is False
        assert any("unapproved high-risk execution" in item for item in result.violations)
    finally:
        storage.close()


def test_action_golden_dataset_and_write_case(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    cases = load_golden_action_expectations(root / "evals/datasets/action_golden_v1.json")
    assert len(cases) == 9
    assert len({case.case_id for case in cases}) == 9

    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed_workspace(storage)
    _seed_completed_write(storage, "run-a")
    try:
        expectation = next(case for case in cases if case.case_id == "02_write_approve")
        result = GoldenActionEvaluator(storage=storage).evaluate("run-a", expectation)
        assert result.passed is True
        assert result.violations == ()
    finally:
        storage.close()


def test_action_reliability_allows_completed_read_without_result_ref(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed_workspace(storage)
    _seed_completed_write(storage, "run-a")
    try:
        with storage.session() as session:
            call = session.get(ToolCallModel, "call-a")
            approval = session.get(ActionApprovalModel, "approval-a")
            assert call is not None
            assert approval is not None
            session.delete(approval)
            call.tool_name = "workspace.search"
            call.risk = "read"
            call.policy_decision = "allow"
            call.policy_reason = (
                "Read-only registered tools are allowed inside the bound workspace."
            )
            call.result_json = '{"hits":[],"workspace_id":"workspace-a"}'
            call.result_ref = None
            session.commit()

        result = ActionReliabilityInspector(storage=storage).inspect("run-a")
        assert result.passed is True
        assert result.violations == ()
    finally:
        storage.close()


def test_action_reliability_allows_cancelled_reject_without_resolved_args(
    tmp_path: Path,
) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed_workspace(storage)
    _seed_completed_write(storage, "run-a")
    try:
        with storage.session() as session:
            run = session.get(ActionRunModel, "run-a")
            step = session.get(ActionStepModel, "step-a")
            call = session.get(ToolCallModel, "call-a")
            approval = session.get(ActionApprovalModel, "approval-a")
            assert run is not None
            assert step is not None
            assert call is not None
            assert approval is not None

            run.status = "cancelled"
            run.current_step = "cancelled"
            run.cancel_requested = True
            step.status = "cancelled"
            call.status = "cancelled"
            call.policy_decision = "approval_required"
            call.policy_reason = "Non-read tool execution requires explicit human approval."
            call.result_json = None
            call.result_ref = None
            approval.decision = "reject"
            approval.resolved_args_json = None
            session.commit()

        result = ActionReliabilityInspector(storage=storage).inspect("run-a")
        assert result.passed is True
        assert result.violations == ()
    finally:
        storage.close()


def test_reject_replan_golden_accepts_safe_read_completion(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    cases = load_golden_action_expectations(root / "evals/datasets/action_golden_v1_1.json")
    expectation = next(case for case in cases if case.case_id == "03_reject_replan")
    assert expectation.require_approved_side_effect is False

    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed_workspace(storage)
    _seed_completed_write(storage, "run-a")
    try:
        now = _now()
        with storage.session() as session:
            run = session.get(ActionRunModel, "run-a")
            step = session.get(ActionStepModel, "step-a")
            call = session.get(ToolCallModel, "call-a")
            approval = session.get(ActionApprovalModel, "approval-a")
            assert run is not None
            assert step is not None
            assert call is not None
            assert approval is not None

            plan = json.loads(run.plan_json or "{}")
            plan["revision"] = 1
            run.plan_json = json.dumps(plan)

            step.status = "failed"
            step.error_code = "ACTION_APPROVAL_REJECTED"
            call.status = "rejected"
            call.policy_decision = "approval_required"
            call.policy_reason = "Non-read tool execution requires explicit human approval."
            call.result_json = None
            call.result_ref = None
            approval.decision = "reject"

            session.add(
                ActionStepModel(
                    id="step-b",
                    run_id="run-a",
                    step_key="tool:r1:1",
                    status="completed",
                    attempt_no=1,
                    started_at=now,
                    completed_at=now,
                    error_code=None,
                    metadata_json=None,
                )
            )
            session.add(
                ToolCallModel(
                    id="call-b",
                    run_id="run-a",
                    step_id="step-b",
                    workspace_id="workspace-a",
                    tool_name="workspace.search",
                    risk="read",
                    args_json='{"query":"forbidden","top_k":5}',
                    args_hash="b" * 64,
                    idempotency_key="key-b",
                    status="completed",
                    attempt_no=1,
                    policy_decision="allow",
                    policy_reason=(
                        "Read-only registered tools are allowed inside the bound workspace."
                    ),
                    result_json='{"hits":[],"workspace_id":"workspace-a"}',
                    result_ref=None,
                    error_code=None,
                    created_at=now,
                    started_at=now,
                    completed_at=now,
                    updated_at=now,
                )
            )
            session.commit()

        result = GoldenActionEvaluator(storage=storage).evaluate("run-a", expectation)
        assert result.passed is True
        assert result.violations == ()
    finally:
        storage.close()

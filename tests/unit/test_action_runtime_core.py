from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from nexus_core.action import (
    ActionExecutionCoordinator,
    ActionRunCreate,
    ActionService,
    ApprovalResolveInput,
    PersistedActionPlan,
    build_builtin_tool_registry,
)
from nexus_core.action.schemas import ActionPlanOutput, ActionPlanStep
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.paths import AppPaths
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ActionRunModel, ArtifactVersionModel, WorkspaceModel
from sqlalchemy import select


def _seed(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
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


def _artifact_plan() -> PersistedActionPlan:
    return PersistedActionPlan(
        revision=0,
        plan=ActionPlanOutput(
            summary="Create one report artifact.",
            steps=[
                ActionPlanStep(
                    objective="Create report",
                    tool_name="artifact.create",
                    arguments={
                        "title": "Action report",
                        "relative_path": "reports/action.md",
                        "content": "approved content",
                    },
                    reason="The user asked for a persisted report.",
                    success_criteria="The workspace artifact exists with the requested content.",
                )
            ],
        ),
    )


def test_write_action_requires_persisted_approval_then_executes_once(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        paths = AppPaths.resolve(tmp_path / "appdata")
        paths.ensure()
        runtime = ModelGatewayRuntime(credential_store=MemoryCredentialStore())
        registry = build_builtin_tool_registry()
        try:
            with storage.session() as session:
                run = ActionService(session, registry=registry).create_run(
                    ActionRunCreate(workspace_id="workspace-a", goal="Create a report")
                )
                row = session.get(ActionRunModel, run.id)
                assert row is not None
                row.plan_json = _artifact_plan().model_dump_json()
                session.commit()

            coordinator = ActionExecutionCoordinator(
                storage=storage,
                registry=registry,
                model_runtime=runtime,
                vector_index=None,
                app_paths=paths,
            )
            selection = coordinator.next_planned_step(run.id)
            assert selection is not None
            waiting = coordinator.prepare(run.id, selection)
            assert waiting.outcome == "waiting_approval"
            assert waiting.approval_id is not None

            with storage.session() as session:
                detail = ActionService(session, registry=registry).get_detail(run.id)
                assert detail.run.status == "waiting_approval"
                assert len(detail.approvals) == 1
                ActionService(session, registry=registry).resolve_approval(
                    waiting.approval_id,
                    ApprovalResolveInput(decision="approve"),
                )

            selection = coordinator.next_planned_step(run.id)
            assert selection is not None
            ready = coordinator.prepare(run.id, selection)
            assert ready.outcome == "ready"
            result = await coordinator.execute(ready.tool_call_id)
            assert result.recovered is False

            # Re-entering the same durable ToolCall must reuse the persisted result rather than
            # creating another artifact version.
            repeated = await coordinator.execute(ready.tool_call_id)
            assert repeated.recovered is True
            with storage.session() as session:
                versions = list(
                    session.scalars(
                        select(ArtifactVersionModel).where(
                            ArtifactVersionModel.created_by_tool_call_id == ready.tool_call_id
                        )
                    )
                )
                assert len(versions) == 1
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_approval_edit_revalidates_arguments_and_uses_edited_payload(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed(storage)
    paths = AppPaths.resolve(tmp_path / "appdata")
    paths.ensure()
    runtime = ModelGatewayRuntime(credential_store=MemoryCredentialStore())
    registry = build_builtin_tool_registry()
    try:
        with storage.session() as session:
            run = ActionService(session, registry=registry).create_run(
                ActionRunCreate(workspace_id="workspace-a", goal="Create a report")
            )
            row = session.get(ActionRunModel, run.id)
            assert row is not None
            row.plan_json = _artifact_plan().model_dump_json()
            session.commit()

        coordinator = ActionExecutionCoordinator(
            storage=storage,
            registry=registry,
            model_runtime=runtime,
            vector_index=None,
            app_paths=paths,
        )
        selection = coordinator.next_planned_step(run.id)
        assert selection is not None
        waiting = coordinator.prepare(run.id, selection)
        assert waiting.approval_id is not None
        with storage.session() as session:
            resolved = ActionService(session, registry=registry).resolve_approval(
                waiting.approval_id,
                ApprovalResolveInput(
                    decision="edit",
                    arguments={
                        "title": "Edited report",
                        "relative_path": "reports/edited.md",
                        "content": "edited content",
                        "media_type": "text/markdown",
                    },
                ),
            )
            assert resolved.resolved_arguments is not None
            assert resolved.resolved_arguments["relative_path"] == "reports/edited.md"
    finally:
        asyncio.run(runtime.close())
        storage.close()


def test_crash_after_artifact_commit_is_recovered_without_duplicate_side_effect(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        from nexus_core.action import (
            ARTIFACT_WRITE,
            ToolInvocationContext,
        )
        from nexus_core.action.repository import ToolCallRepository

        storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        paths = AppPaths.resolve(tmp_path / "appdata")
        paths.ensure()
        runtime = ModelGatewayRuntime(credential_store=MemoryCredentialStore())
        registry = build_builtin_tool_registry()
        try:
            with storage.session() as session:
                run = ActionService(session, registry=registry).create_run(
                    ActionRunCreate(workspace_id="workspace-a", goal="Create a report")
                )
                row = session.get(ActionRunModel, run.id)
                assert row is not None
                row.plan_json = _artifact_plan().model_dump_json()
                session.commit()

            coordinator = ActionExecutionCoordinator(
                storage=storage,
                registry=registry,
                model_runtime=runtime,
                vector_index=None,
                app_paths=paths,
            )
            selection = coordinator.next_planned_step(run.id)
            assert selection is not None
            waiting = coordinator.prepare(run.id, selection)
            assert waiting.approval_id is not None
            with storage.session() as session:
                ActionService(session, registry=registry).resolve_approval(
                    waiting.approval_id,
                    ApprovalResolveInput(decision="approve"),
                )
            selection = coordinator.next_planned_step(run.id)
            assert selection is not None
            ready = coordinator.prepare(run.id, selection)

            # Simulate the exact crash window: the registered handler commits the artifact/version,
            # but the durable ToolCall has not yet persisted its result_json/completed status.
            with storage.session() as session:
                call = ToolCallRepository(session).get(ready.tool_call_id)
                assert call is not None
                call.status = "running"
                session.commit()
                contract = registry.require(call.tool_name)
                payload = registry.validate_input(call.tool_name, selection.step.arguments)
                context = ToolInvocationContext(
                    session=session,
                    workspace_id="workspace-a",
                    app_paths=paths,
                    granted_permissions=frozenset({ARTIFACT_WRITE}),
                    approval_granted=True,
                    action_run_id=run.id,
                    tool_call_id=call.id,
                )
                await contract.handler.invoke(payload, context)

            recovered = await coordinator.execute(ready.tool_call_id)
            assert recovered.recovered is True
            with storage.session() as session:
                versions = list(
                    session.scalars(
                        select(ArtifactVersionModel).where(
                            ArtifactVersionModel.created_by_tool_call_id == ready.tool_call_id
                        )
                    )
                )
                assert len(versions) == 1
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_cancel_waiting_approval_propagates_to_unfinished_children(tmp_path: Path) -> None:
    from nexus_core.action.repository import (
        ActionApprovalRepository,
        ActionStepRepository,
        ToolCallRepository,
    )

    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed(storage)
    paths = AppPaths.resolve(tmp_path / "appdata")
    paths.ensure()
    runtime = ModelGatewayRuntime(credential_store=MemoryCredentialStore())
    registry = build_builtin_tool_registry()
    try:
        with storage.session() as session:
            run = ActionService(session, registry=registry).create_run(
                ActionRunCreate(workspace_id="workspace-a", goal="Create a report")
            )
            row = session.get(ActionRunModel, run.id)
            assert row is not None
            row.plan_json = _artifact_plan().model_dump_json()
            session.commit()
        coordinator = ActionExecutionCoordinator(
            storage=storage,
            registry=registry,
            model_runtime=runtime,
            vector_index=None,
            app_paths=paths,
        )
        selection = coordinator.next_planned_step(run.id)
        assert selection is not None
        waiting = coordinator.prepare(run.id, selection)
        assert waiting.outcome == "waiting_approval"

        with storage.session() as session:
            cancelled = ActionService(session, registry=registry).request_cancel(run.id)
            assert cancelled.status == "cancelled"
            step = ActionStepRepository(session).list_for_run(run.id)[-1]
            call = ToolCallRepository(session).list_for_run(run.id)[-1]
            approval = ActionApprovalRepository(session).list_for_run(run.id)[-1]
            assert step.status == "cancelled"
            assert call.status == "cancelled"
            assert approval.status == "resolved"
            assert approval.decision == "reject"
    finally:
        asyncio.run(runtime.close())
        storage.close()


def test_orphan_file_from_hard_crash_is_adopted_by_same_tool_call(tmp_path: Path) -> None:
    from nexus_core.action.repository import ArtifactRepository

    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed(storage)
    paths = AppPaths.resolve(tmp_path / "appdata")
    paths.ensure()
    runtime = ModelGatewayRuntime(credential_store=MemoryCredentialStore())
    registry = build_builtin_tool_registry()
    try:
        with storage.session() as session:
            run = ActionService(session, registry=registry).create_run(
                ActionRunCreate(workspace_id="workspace-a", goal="Create a report")
            )
            row = session.get(ActionRunModel, run.id)
            assert row is not None
            row.plan_json = _artifact_plan().model_dump_json()
            session.commit()
        coordinator = ActionExecutionCoordinator(
            storage=storage,
            registry=registry,
            model_runtime=runtime,
            vector_index=None,
            app_paths=paths,
        )
        selection = coordinator.next_planned_step(run.id)
        assert selection is not None
        waiting = coordinator.prepare(run.id, selection)
        assert waiting.approval_id is not None
        with storage.session() as session:
            ActionService(session, registry=registry).resolve_approval(
                waiting.approval_id,
                ApprovalResolveInput(decision="approve"),
            )
        selection = coordinator.next_planned_step(run.id)
        assert selection is not None
        ready = coordinator.prepare(run.id, selection)

        # Simulate process death after atomic file rename but before the artifact
        # transaction commit.
        orphan = paths.artifacts_dir / "workspaces" / "workspace-a" / "reports" / "action.md"
        orphan.parent.mkdir(parents=True, exist_ok=True)
        orphan.write_text("approved content", encoding="utf-8")
        with storage.session() as session:
            assert (
                ArtifactRepository(session).find_by_path("workspace-a", "reports/action.md") is None
            )

        recovered = asyncio.run(coordinator.execute(ready.tool_call_id))
        assert recovered.recovered is True
        with storage.session() as session:
            artifact = ArtifactRepository(session).find_by_path("workspace-a", "reports/action.md")
            assert artifact is not None
            assert artifact.id == ready.tool_call_id
            assert artifact.current_version == 1
    finally:
        asyncio.run(runtime.close())
        storage.close()

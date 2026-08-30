from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.orm import Session

from nexus_core.storage.models import (
    ActionApprovalModel,
    ActionRunModel,
    ActionStepModel,
    ArtifactModel,
    ArtifactVersionModel,
    TaskModel,
    ToolCallModel,
)


class ActionRunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, run_id: str) -> ActionRunModel | None:
        return self.session.get(ActionRunModel, run_id)

    def add(self, run: ActionRunModel) -> None:
        self.session.add(run)

    def list_for_workspace(self, workspace_id: str, *, limit: int = 50) -> list[ActionRunModel]:
        statement = (
            select(ActionRunModel)
            .where(ActionRunModel.workspace_id == workspace_id)
            .order_by(ActionRunModel.updated_at.desc(), ActionRunModel.created_at.desc())
            .limit(limit)
        )
        return list(self.session.scalars(statement))

    def claim_next_for_execution(self, *, worker_id: str, now: datetime) -> ActionRunModel | None:
        candidate_id = self.session.scalar(
            select(ActionRunModel.id)
            .where(
                ActionRunModel.status == "pending",
                ActionRunModel.cancel_requested.is_(False),
            )
            .order_by(ActionRunModel.created_at.asc(), ActionRunModel.id.asc())
            .limit(1)
        )
        if candidate_id is None:
            return None
        result = cast(
            CursorResult[Any],
            self.session.execute(
                update(ActionRunModel)
                .where(
                    ActionRunModel.id == candidate_id,
                    ActionRunModel.status == "pending",
                    ActionRunModel.cancel_requested.is_(False),
                )
                .values(
                    status="running",
                    lock_owner=worker_id,
                    locked_at=now,
                    started_at=func.coalesce(ActionRunModel.started_at, now),
                    updated_at=now,
                    error_code=None,
                )
            ),
        )
        if result.rowcount != 1:
            self.session.rollback()
            return None
        run = self.session.get(ActionRunModel, candidate_id)
        if run is None:
            self.session.rollback()
            return None
        self.session.commit()
        return run

    def running_unfinished(self) -> list[ActionRunModel]:
        statement = select(ActionRunModel).where(ActionRunModel.status == "running")
        return list(self.session.scalars(statement))

    def cancel_unfinished_children(self, run_id: str, *, now: datetime) -> None:
        self.session.execute(
            update(ActionStepModel)
            .where(
                ActionStepModel.run_id == run_id,
                ActionStepModel.status.in_(("pending", "running", "waiting_approval")),
            )
            .values(
                status="cancelled",
                completed_at=func.coalesce(ActionStepModel.completed_at, now),
                error_code=None,
            )
        )
        self.session.execute(
            update(ToolCallModel)
            .where(
                ToolCallModel.run_id == run_id,
                ToolCallModel.status.in_(("pending", "running", "waiting_approval")),
            )
            .values(
                status="cancelled",
                completed_at=func.coalesce(ToolCallModel.completed_at, now),
                updated_at=now,
                error_code=None,
            )
        )
        self.session.execute(
            update(ActionApprovalModel)
            .where(
                ActionApprovalModel.run_id == run_id,
                ActionApprovalModel.status == "pending",
            )
            .values(status="resolved", decision="reject", decided_at=now)
        )


class ActionStepRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, step: ActionStepModel) -> None:
        self.session.add(step)

    def list_for_run(self, run_id: str) -> list[ActionStepModel]:
        statement = (
            select(ActionStepModel)
            .where(ActionStepModel.run_id == run_id)
            .order_by(ActionStepModel.started_at.asc(), ActionStepModel.id.asc())
        )
        return list(self.session.scalars(statement))

    def latest_for_key(self, run_id: str, step_key: str) -> ActionStepModel | None:
        statement = (
            select(ActionStepModel)
            .where(
                ActionStepModel.run_id == run_id,
                ActionStepModel.step_key == step_key,
            )
            .order_by(ActionStepModel.attempt_no.desc())
            .limit(1)
        )
        return self.session.scalar(statement)

    def next_attempt_no(self, run_id: str, step_key: str) -> int:
        latest = self.latest_for_key(run_id, step_key)
        return 1 if latest is None else latest.attempt_no + 1


class ToolCallRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, tool_call_id: str) -> ToolCallModel | None:
        return self.session.get(ToolCallModel, tool_call_id)

    def add(self, call: ToolCallModel) -> None:
        self.session.add(call)

    def list_for_run(self, run_id: str) -> list[ToolCallModel]:
        statement = (
            select(ToolCallModel)
            .where(ToolCallModel.run_id == run_id)
            .order_by(ToolCallModel.created_at.asc(), ToolCallModel.id.asc())
        )
        return list(self.session.scalars(statement))

    def for_step(self, step_id: str) -> ToolCallModel | None:
        return self.session.scalar(
            select(ToolCallModel)
            .where(ToolCallModel.step_id == step_id)
            .order_by(ToolCallModel.created_at.desc())
            .limit(1)
        )

    def get_by_idempotency_key(self, key: str) -> ToolCallModel | None:
        return self.session.scalar(
            select(ToolCallModel).where(ToolCallModel.idempotency_key == key).limit(1)
        )


class ActionApprovalRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, approval_id: str) -> ActionApprovalModel | None:
        return self.session.get(ActionApprovalModel, approval_id)

    def add(self, approval: ActionApprovalModel) -> None:
        self.session.add(approval)

    def for_tool_call(self, tool_call_id: str) -> ActionApprovalModel | None:
        return self.session.scalar(
            select(ActionApprovalModel)
            .where(ActionApprovalModel.tool_call_id == tool_call_id)
            .limit(1)
        )

    def list_for_run(self, run_id: str) -> list[ActionApprovalModel]:
        statement = (
            select(ActionApprovalModel)
            .where(ActionApprovalModel.run_id == run_id)
            .order_by(ActionApprovalModel.requested_at.asc(), ActionApprovalModel.id.asc())
        )
        return list(self.session.scalars(statement))


class ArtifactRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, artifact_id: str) -> ArtifactModel | None:
        return self.session.get(ArtifactModel, artifact_id)

    def get_for_workspace(self, artifact_id: str, workspace_id: str) -> ArtifactModel | None:
        statement = select(ArtifactModel).where(
            ArtifactModel.id == artifact_id,
            ArtifactModel.workspace_id == workspace_id,
            ArtifactModel.archived_at.is_(None),
        )
        return self.session.scalar(statement)

    def find_by_path(self, workspace_id: str, relative_path: str) -> ArtifactModel | None:
        statement = select(ArtifactModel).where(
            ArtifactModel.workspace_id == workspace_id,
            ArtifactModel.relative_path == relative_path,
        )
        return self.session.scalar(statement)

    def version_for_tool_call(self, tool_call_id: str) -> ArtifactVersionModel | None:
        return self.session.scalar(
            select(ArtifactVersionModel)
            .where(ArtifactVersionModel.created_by_tool_call_id == tool_call_id)
            .order_by(ArtifactVersionModel.created_at.desc())
            .limit(1)
        )

    def add(self, artifact: ArtifactModel) -> None:
        self.session.add(artifact)

    def add_version(self, version: ArtifactVersionModel) -> None:
        self.session.add(version)


class TaskRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, task_id: str) -> TaskModel | None:
        return self.session.get(TaskModel, task_id)

    def get_for_workspace(self, task_id: str, workspace_id: str) -> TaskModel | None:
        statement = select(TaskModel).where(
            TaskModel.id == task_id,
            TaskModel.workspace_id == workspace_id,
        )
        return self.session.scalar(statement)

    def add(self, task: TaskModel) -> None:
        self.session.add(task)

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.action.repository import ArtifactRepository, TaskRepository
from nexus_core.action.sandbox import WorkspaceSandbox
from nexus_core.action.schemas import (
    ArtifactCreateInput,
    ArtifactOutput,
    ArtifactWriteInput,
    TaskCreateInput,
    TaskOutput,
    TaskUpdateInput,
)
from nexus_core.errors import ApiError
from nexus_core.paths import AppPaths
from nexus_core.storage.models import (
    ArtifactModel,
    ArtifactVersionModel,
    TaskModel,
    WorkspaceModel,
    utc_now,
)

_ALLOWED_ARTIFACT_MEDIA_TYPES = {"text/markdown", "text/plain"}
_ALLOWED_ARTIFACT_SUFFIXES = {".md", ".txt"}


class ArtifactService:
    def __init__(self, session: Session, app_paths: AppPaths) -> None:
        self.session = session
        self.repository = ArtifactRepository(session)
        self.sandbox = WorkspaceSandbox(app_paths)

    def create(
        self,
        workspace_id: str,
        payload: ArtifactCreateInput,
        *,
        action_run_id: str | None = None,
        tool_call_id: str | None = None,
    ) -> ArtifactOutput:
        self._require_workspace(workspace_id)
        self._validate_media_type(payload.media_type)
        resolved = self.sandbox.resolve(workspace_id, payload.relative_path, create_parent=True)
        if Path(resolved.relative_path).suffix.lower() not in _ALLOWED_ARTIFACT_SUFFIXES:
            raise ApiError(
                code="ARTIFACT_TYPE_UNSUPPORTED",
                message="V1 artifacts are limited to Markdown and plain-text files.",
                status_code=422,
            )
        if self.repository.find_by_path(workspace_id, resolved.relative_path) is not None:
            raise ApiError(
                code="ARTIFACT_PATH_CONFLICT",
                message="An artifact already uses this workspace-relative path.",
                status_code=409,
            )
        if resolved.absolute_path.exists():
            raise ApiError(
                code="ARTIFACT_PATH_CONFLICT",
                message="A file already exists at the requested artifact path.",
                status_code=409,
            )

        now = utc_now()
        content_bytes = payload.content.encode("utf-8")
        digest = hashlib.sha256(content_bytes).hexdigest()
        artifact = ArtifactModel(
            id=tool_call_id or str(uuid4()),
            workspace_id=workspace_id,
            title=payload.title.strip(),
            relative_path=resolved.relative_path,
            media_type=payload.media_type,
            current_version=1,
            created_by_action_run_id=action_run_id,
            created_at=now,
            updated_at=now,
            archived_at=None,
        )
        version = ArtifactVersionModel(
            id=str(uuid4()),
            artifact_id=artifact.id,
            version=1,
            content_hash=digest,
            byte_size=len(content_bytes),
            created_by_tool_call_id=tool_call_id,
            created_at=now,
        )
        self.repository.add(artifact)
        self.repository.add_version(version)
        self.session.flush()

        try:
            _atomic_write_new(resolved.absolute_path, content_bytes)
            self.session.commit()
        except Exception:
            self.session.rollback()
            resolved.absolute_path.unlink(missing_ok=True)
            raise
        return _artifact_output(artifact, version)

    def write(
        self,
        workspace_id: str,
        payload: ArtifactWriteInput,
        *,
        tool_call_id: str | None = None,
    ) -> ArtifactOutput:
        self._require_workspace(workspace_id)
        artifact = self.repository.get_for_workspace(payload.artifact_id, workspace_id)
        if artifact is None:
            raise ApiError(
                code="ARTIFACT_NOT_FOUND",
                message="The artifact does not exist in this workspace.",
                status_code=404,
            )

        resolved = self.sandbox.resolve(workspace_id, artifact.relative_path, create_parent=True)
        old_bytes = resolved.absolute_path.read_bytes() if resolved.absolute_path.exists() else None
        new_bytes = payload.content.encode("utf-8")
        now = utc_now()
        next_version = artifact.current_version + 1
        version = ArtifactVersionModel(
            id=str(uuid4()),
            artifact_id=artifact.id,
            version=next_version,
            content_hash=hashlib.sha256(new_bytes).hexdigest(),
            byte_size=len(new_bytes),
            created_by_tool_call_id=tool_call_id,
            created_at=now,
        )
        artifact.current_version = next_version
        artifact.updated_at = now
        self.repository.add_version(version)
        self.session.flush()

        try:
            _atomic_replace(resolved.absolute_path, new_bytes)
            self.session.commit()
        except Exception:
            self.session.rollback()
            if old_bytes is None:
                resolved.absolute_path.unlink(missing_ok=True)
            else:
                _atomic_replace(resolved.absolute_path, old_bytes)
            raise
        return _artifact_output(artifact, version)

    @staticmethod
    def _validate_media_type(media_type: str) -> None:
        if media_type not in _ALLOWED_ARTIFACT_MEDIA_TYPES:
            raise ApiError(
                code="ARTIFACT_TYPE_UNSUPPORTED",
                message="V1 artifacts are limited to Markdown and plain-text files.",
                status_code=422,
            )

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.session.get(WorkspaceModel, workspace_id)
        if workspace is None or workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="The workspace does not exist or is archived.",
                status_code=404,
            )
        return workspace


class TaskService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.repository = TaskRepository(session)

    def create(
        self,
        workspace_id: str,
        payload: TaskCreateInput,
        *,
        action_run_id: str | None = None,
        tool_call_id: str | None = None,
    ) -> TaskOutput:
        self._require_workspace(workspace_id)
        now = utc_now()
        task = TaskModel(
            id=tool_call_id or str(uuid4()),
            workspace_id=workspace_id,
            title=payload.title.strip(),
            description=payload.description,
            status="todo",
            due_at=payload.due_at,
            created_by_action_run_id=action_run_id,
            created_at=now,
            updated_at=now,
        )
        self.repository.add(task)
        self.session.commit()
        return _task_output(task)

    def update(self, workspace_id: str, payload: TaskUpdateInput) -> TaskOutput:
        self._require_workspace(workspace_id)
        task = self.repository.get_for_workspace(payload.task_id, workspace_id)
        if task is None:
            raise ApiError(
                code="TASK_NOT_FOUND",
                message="The task does not exist in this workspace.",
                status_code=404,
            )
        mutable_fields = payload.model_fields_set - {"task_id"}
        if not mutable_fields:
            raise ApiError(
                code="TASK_UPDATE_EMPTY",
                message="At least one task field must be supplied for update.",
                status_code=422,
            )
        if "title" in mutable_fields:
            if payload.title is None:
                raise ApiError(
                    code="TASK_TITLE_REQUIRED",
                    message="Task title cannot be cleared.",
                    status_code=422,
                )
            task.title = payload.title.strip()
        if "description" in mutable_fields:
            task.description = payload.description
        if "status" in mutable_fields:
            if payload.status is None:
                raise ApiError(
                    code="TASK_STATUS_REQUIRED",
                    message="Task status cannot be cleared.",
                    status_code=422,
                )
            task.status = payload.status
        if "due_at" in mutable_fields:
            task.due_at = payload.due_at
        task.updated_at = utc_now()
        self.session.commit()
        return _task_output(task)

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.session.get(WorkspaceModel, workspace_id)
        if workspace is None or workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="The workspace does not exist or is archived.",
                status_code=404,
            )
        return workspace


def _artifact_output(artifact: ArtifactModel, version: ArtifactVersionModel) -> ArtifactOutput:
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


def _atomic_write_new(path: Path, content: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temp.open("xb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        # The caller already checked for conflicts; replace is intentionally not used for create.
        if path.exists():
            raise ApiError(
                code="ARTIFACT_PATH_CONFLICT",
                message="A file already exists at the requested artifact path.",
                status_code=409,
            )
        temp.rename(path)
    finally:
        temp.unlink(missing_ok=True)


def _atomic_replace(path: Path, content: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

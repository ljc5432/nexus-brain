from __future__ import annotations

from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.storage.models import WorkspaceModel, utc_now
from nexus_core.workspace.repository import WorkspaceContextRepository, WorkspaceRepository
from nexus_core.workspace.schemas import (
    WorkspaceContextRead,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)


def workspace_name_key(name: str) -> str:
    """Normalize names for duplicate detection without changing the name shown to users."""

    return " ".join(name.split()).casefold()


class WorkspaceService:
    """Business rules for the top-level Nexus-Brain workspace boundary."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.workspaces = WorkspaceRepository(session)
        self.context = WorkspaceContextRepository(session)

    def list_workspaces(self, *, include_archived: bool = False) -> list[WorkspaceRead]:
        items = self.workspaces.list(include_archived=include_archived)
        return [WorkspaceRead.model_validate(item) for item in items]

    def get_workspace(self, workspace_id: str) -> WorkspaceRead:
        return WorkspaceRead.model_validate(self._require_workspace(workspace_id))

    def create_workspace(self, payload: WorkspaceCreate) -> WorkspaceRead:
        now = utc_now()
        workspace = WorkspaceModel(
            id=str(uuid4()),
            name=payload.name,
            name_key=workspace_name_key(payload.name),
            description=payload.description,
            created_at=now,
            updated_at=now,
            archived_at=None,
        )
        self.workspaces.add(workspace)

        try:
            # Flush the parent row before app_state points at it. The explicit order matters with
            # SQLite foreign_keys=ON because no ORM relationship is needed for this simple model.
            self.session.flush()
            # The very first workspace becomes active automatically. This creates a useful first-run
            # experience while later workspace creation leaves the user's current context untouched.
            if self.context.state().active_workspace_id is None:
                self.context.set_active(workspace.id)
            self.session.commit()
        except IntegrityError as error:
            self._raise_name_conflict(error)

        return WorkspaceRead.model_validate(workspace)

    def update_workspace(self, workspace_id: str, payload: WorkspaceUpdate) -> WorkspaceRead:
        workspace = self._require_active_workspace(workspace_id)
        if "name" in payload.model_fields_set and payload.name is not None:
            workspace.name = payload.name
            workspace.name_key = workspace_name_key(payload.name)
        if "description" in payload.model_fields_set:
            workspace.description = payload.description
        workspace.updated_at = utc_now()
        self._commit_or_name_conflict()
        return WorkspaceRead.model_validate(workspace)

    def archive_workspace(self, workspace_id: str) -> WorkspaceRead:
        workspace = self._require_active_workspace(workspace_id)
        workspace.archived_at = utc_now()
        workspace.updated_at = workspace.archived_at

        state = self.context.state()
        if state.active_workspace_id == workspace.id:
            replacement = self.workspaces.first_active(excluding_id=workspace.id)
            self.context.set_active(replacement.id if replacement is not None else None)

        self.session.commit()
        return WorkspaceRead.model_validate(workspace)

    def get_context(self) -> WorkspaceContextRead:
        workspace = self.context.active_workspace()
        # A defensive repair protects startup from stale IDs created by manual database edits.
        if workspace is not None and workspace.archived_at is not None:
            replacement = self.workspaces.first_active(excluding_id=workspace.id)
            self.context.set_active(replacement.id if replacement is not None else None)
            self.session.commit()
            workspace = replacement

        return WorkspaceContextRead(
            workspace_id=workspace.id if workspace is not None else None,
            workspace=WorkspaceRead.model_validate(workspace) if workspace is not None else None,
        )

    def set_context(self, workspace_id: str | None) -> WorkspaceContextRead:
        workspace: WorkspaceModel | None = None
        if workspace_id is not None:
            workspace = self._require_active_workspace(workspace_id)
        self.context.set_active(workspace_id)
        self.session.commit()
        return WorkspaceContextRead(
            workspace_id=workspace_id,
            workspace=WorkspaceRead.model_validate(workspace) if workspace is not None else None,
        )

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.workspaces.get(workspace_id)
        if workspace is None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="Workspace does not exist.",
                status_code=404,
                details={"workspace_id": workspace_id},
            )
        return workspace

    def _require_active_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self._require_workspace(workspace_id)
        if workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_ARCHIVED",
                message="Archived workspaces cannot be modified or activated.",
                status_code=409,
                details={"workspace_id": workspace_id},
            )
        return workspace

    def _commit_or_name_conflict(self) -> None:
        try:
            self.session.commit()
        except IntegrityError as error:
            self._raise_name_conflict(error)

    def _raise_name_conflict(self, error: IntegrityError) -> None:
        self.session.rollback()
        raise ApiError(
            code="WORKSPACE_NAME_CONFLICT",
            message="An active workspace with this name already exists.",
            status_code=409,
        ) from error

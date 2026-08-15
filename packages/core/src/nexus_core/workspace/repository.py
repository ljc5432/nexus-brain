from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.storage.models import AppStateModel, WorkspaceModel, utc_now


class WorkspaceRepository:
    """Database-only workspace operations.

    Repository methods do not commit. Transaction boundaries remain in WorkspaceService so a
    workspace mutation and active-context mutation can succeed or fail together.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, *, include_archived: bool = False) -> list[WorkspaceModel]:
        statement = select(WorkspaceModel)
        if not include_archived:
            statement = statement.where(WorkspaceModel.archived_at.is_(None))
        statement = statement.order_by(WorkspaceModel.created_at.asc())
        return list(self.session.scalars(statement))

    def get(self, workspace_id: str) -> WorkspaceModel | None:
        return self.session.get(WorkspaceModel, workspace_id)

    def first_active(self, *, excluding_id: str | None = None) -> WorkspaceModel | None:
        statement = select(WorkspaceModel).where(WorkspaceModel.archived_at.is_(None))
        if excluding_id is not None:
            statement = statement.where(WorkspaceModel.id != excluding_id)
        statement = statement.order_by(WorkspaceModel.created_at.asc()).limit(1)
        return self.session.scalar(statement)

    def add(self, workspace: WorkspaceModel) -> None:
        self.session.add(workspace)


class WorkspaceContextRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def state(self) -> AppStateModel:
        state = self.session.get(AppStateModel, 1)
        if state is None:
            # Migration creates the singleton. This guard makes repository behavior deterministic
            # even if a developer manually removed the row while debugging.
            state = AppStateModel(id=1, active_workspace_id=None, updated_at=utc_now())
            self.session.add(state)
            self.session.flush()
        return state

    def active_workspace(self) -> WorkspaceModel | None:
        workspace_id = self.state().active_workspace_id
        return None if workspace_id is None else self.session.get(WorkspaceModel, workspace_id)

    def set_active(self, workspace_id: str | None) -> None:
        state = self.state()
        state.active_workspace_id = workspace_id
        state.updated_at = utc_now()

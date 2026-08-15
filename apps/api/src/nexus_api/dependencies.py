from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from nexus_core.storage import StorageRuntime
from nexus_core.workspace.service import WorkspaceService
from sqlalchemy.orm import Session


def get_storage(request: Request) -> StorageRuntime:
    storage = getattr(request.app.state, "storage", None)
    if not isinstance(storage, StorageRuntime):
        raise RuntimeError("storage runtime is not initialized")
    return storage


def get_session(storage: Annotated[StorageRuntime, Depends(get_storage)]) -> Iterator[Session]:
    # A short-lived Session is created per HTTP request. Services own commit/rollback boundaries;
    # this dependency only owns open/close lifecycle.
    with storage.session() as session:
        yield session


def get_workspace_service(
    session: Annotated[Session, Depends(get_session)],
) -> WorkspaceService:
    return WorkspaceService(session)


StorageDependency = Annotated[StorageRuntime, Depends(get_storage)]
WorkspaceServiceDependency = Annotated[WorkspaceService, Depends(get_workspace_service)]

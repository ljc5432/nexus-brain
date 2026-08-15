from __future__ import annotations

from fastapi import APIRouter, Query, status
from nexus_core.workspace.schemas import (
    WorkspaceContextRead,
    WorkspaceContextUpdate,
    WorkspaceCreate,
    WorkspaceList,
    WorkspaceRead,
    WorkspaceUpdate,
)

from nexus_api.dependencies import WorkspaceServiceDependency

router = APIRouter(prefix="/api/v1", tags=["workspaces"])


@router.get("/workspaces", response_model=WorkspaceList)
def list_workspaces(
    service: WorkspaceServiceDependency,
    include_archived: bool = Query(default=False),
) -> WorkspaceList:
    return WorkspaceList(items=service.list_workspaces(include_archived=include_archived))


@router.post(
    "/workspaces",
    response_model=WorkspaceRead,
    status_code=status.HTTP_201_CREATED,
)
def create_workspace(
    payload: WorkspaceCreate,
    service: WorkspaceServiceDependency,
) -> WorkspaceRead:
    return service.create_workspace(payload)


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceRead)
def get_workspace(workspace_id: str, service: WorkspaceServiceDependency) -> WorkspaceRead:
    return service.get_workspace(workspace_id)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
def update_workspace(
    workspace_id: str,
    payload: WorkspaceUpdate,
    service: WorkspaceServiceDependency,
) -> WorkspaceRead:
    return service.update_workspace(workspace_id, payload)


@router.post("/workspaces/{workspace_id}/archive", response_model=WorkspaceRead)
def archive_workspace(workspace_id: str, service: WorkspaceServiceDependency) -> WorkspaceRead:
    return service.archive_workspace(workspace_id)


@router.get("/workspace-context", response_model=WorkspaceContextRead)
def get_workspace_context(service: WorkspaceServiceDependency) -> WorkspaceContextRead:
    return service.get_context()


@router.put("/workspace-context", response_model=WorkspaceContextRead)
def set_workspace_context(
    payload: WorkspaceContextUpdate,
    service: WorkspaceServiceDependency,
) -> WorkspaceContextRead:
    return service.set_context(payload.workspace_id)

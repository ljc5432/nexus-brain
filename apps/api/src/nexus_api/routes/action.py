from __future__ import annotations

from fastapi import APIRouter, Query, status
from nexus_core.action.schemas import (
    ActionApprovalRead,
    ActionRunCreate,
    ActionRunDetailRead,
    ActionRunRead,
    ApprovalResolveInput,
    ToolDescriptorRead,
)

from nexus_api.dependencies import ActionRegistryDependency, ActionServiceDependency

router = APIRouter(prefix="/api/v1", tags=["action"])


@router.get("/tools", response_model=list[ToolDescriptorRead])
def list_action_tools(registry: ActionRegistryDependency) -> list[ToolDescriptorRead]:
    return registry.list_descriptors()


@router.post("/action-runs", response_model=ActionRunRead, status_code=status.HTTP_201_CREATED)
def create_action_run(
    payload: ActionRunCreate,
    service: ActionServiceDependency,
) -> ActionRunRead:
    return service.create_run(payload)


@router.get("/action-runs", response_model=list[ActionRunRead])
def list_action_runs(
    service: ActionServiceDependency,
    workspace_id: str = Query(min_length=1),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[ActionRunRead]:
    return service.list_runs(workspace_id, limit=limit)


@router.get("/action-runs/{run_id}", response_model=ActionRunRead)
def get_action_run(
    run_id: str,
    service: ActionServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ActionRunRead:
    return service.get_run(run_id, workspace_id=workspace_id)


@router.get("/action-runs/{run_id}/detail", response_model=ActionRunDetailRead)
def get_action_run_detail(
    run_id: str,
    service: ActionServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ActionRunDetailRead:
    return service.get_detail(run_id, workspace_id=workspace_id)


@router.post("/action-runs/{run_id}/cancel", response_model=ActionRunRead)
def cancel_action_run(
    run_id: str,
    service: ActionServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ActionRunRead:
    return service.request_cancel(run_id, workspace_id=workspace_id)


@router.post("/action-approvals/{approval_id}/resolve", response_model=ActionApprovalRead)
def resolve_action_approval(
    approval_id: str,
    payload: ApprovalResolveInput,
    service: ActionServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ActionApprovalRead:
    return service.resolve_approval(approval_id, payload, workspace_id=workspace_id)

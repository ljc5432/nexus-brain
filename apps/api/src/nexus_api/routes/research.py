from __future__ import annotations

from fastapi import APIRouter, Query, status
from nexus_core.research.schemas import (
    ResearchReportRead,
    ResearchRunCreate,
    ResearchRunDetailRead,
    ResearchRunList,
    ResearchRunRead,
)

from nexus_api.dependencies import ResearchServiceDependency

router = APIRouter(prefix="/api/v1/research-runs", tags=["research"])


@router.post("", response_model=ResearchRunRead, status_code=status.HTTP_201_CREATED)
def create_research_run(
    payload: ResearchRunCreate,
    service: ResearchServiceDependency,
) -> ResearchRunRead:
    return service.create_run(payload)


@router.get("", response_model=ResearchRunList)
def list_research_runs(
    service: ResearchServiceDependency,
    workspace_id: str = Query(min_length=1),
    limit: int = Query(default=50, ge=1, le=100),
) -> ResearchRunList:
    return ResearchRunList(items=service.list_runs(workspace_id, limit=limit))


@router.get("/{run_id}", response_model=ResearchRunRead)
def get_research_run(
    run_id: str,
    service: ResearchServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ResearchRunRead:
    return service.get_run(run_id, workspace_id=workspace_id)


@router.get("/{run_id}/detail", response_model=ResearchRunDetailRead)
def get_research_run_detail(
    run_id: str,
    service: ResearchServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ResearchRunDetailRead:
    return service.get_detail(run_id, workspace_id=workspace_id)


@router.get("/{run_id}/report", response_model=ResearchReportRead)
def get_research_report(
    run_id: str,
    service: ResearchServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ResearchReportRead:
    return service.get_report(run_id, workspace_id=workspace_id)


@router.post("/{run_id}/pause", response_model=ResearchRunRead)
def pause_research_run(
    run_id: str,
    service: ResearchServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ResearchRunRead:
    return service.request_pause(run_id, workspace_id=workspace_id)


@router.post("/{run_id}/resume", response_model=ResearchRunRead)
def resume_research_run(
    run_id: str,
    service: ResearchServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ResearchRunRead:
    return service.resume_run(run_id, workspace_id=workspace_id)


@router.post("/{run_id}/cancel", response_model=ResearchRunRead)
def cancel_research_run(
    run_id: str,
    service: ResearchServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> ResearchRunRead:
    return service.request_cancel(run_id, workspace_id=workspace_id)

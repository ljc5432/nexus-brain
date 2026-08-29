from __future__ import annotations

from fastapi import APIRouter, Response, status
from nexus_core.memory.schemas import (
    MemoryCandidateConfirm,
    MemoryCandidateReject,
    MemoryOverviewRead,
    MemoryRead,
    MemoryUpdate,
)

from nexus_api.dependencies import MemoryServiceDependency

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


@router.get("/overview", response_model=MemoryOverviewRead)
def memory_overview(
    workspace_id: str,
    service: MemoryServiceDependency,
) -> MemoryOverviewRead:
    return service.overview(workspace_id)


@router.post("/candidates/{candidate_id}/confirm", response_model=MemoryRead)
def confirm_candidate(
    candidate_id: str,
    payload: MemoryCandidateConfirm,
    service: MemoryServiceDependency,
) -> MemoryRead:
    return service.confirm_candidate(candidate_id, payload)


@router.post("/candidates/{candidate_id}/reject", status_code=status.HTTP_204_NO_CONTENT)
def reject_candidate(
    candidate_id: str,
    payload: MemoryCandidateReject,
    service: MemoryServiceDependency,
) -> Response:
    service.reject_candidate(candidate_id, payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/memories/{memory_id}", response_model=MemoryRead)
def update_memory(
    memory_id: str,
    payload: MemoryUpdate,
    service: MemoryServiceDependency,
) -> MemoryRead:
    return service.update_memory(memory_id, payload)


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(
    memory_id: str,
    workspace_id: str,
    service: MemoryServiceDependency,
) -> Response:
    service.delete_memory(memory_id, workspace_id=workspace_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

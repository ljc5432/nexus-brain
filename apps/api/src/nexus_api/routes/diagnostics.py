from __future__ import annotations

from fastapi import APIRouter, Query
from nexus_core.observability import (
    DiagnosticsExportRead,
    DiagnosticsExportRequest,
    DiagnosticsSnapshotRead,
)

from nexus_api.dependencies import DiagnosticsServiceDependency

router = APIRouter(prefix="/api/v1/diagnostics", tags=["diagnostics"])


@router.get("/snapshot", response_model=DiagnosticsSnapshotRead)
def snapshot(
    service: DiagnosticsServiceDependency,
    event_limit: int = Query(default=500, ge=50, le=2000),
    correlation_id: str | None = Query(default=None, min_length=1, max_length=128),
) -> DiagnosticsSnapshotRead:
    return service.snapshot(event_limit=event_limit, correlation_id=correlation_id)


@router.post("/export", response_model=DiagnosticsExportRead)
def export_bundle(
    service: DiagnosticsServiceDependency,
    payload: DiagnosticsExportRequest | None = None,
) -> DiagnosticsExportRead:
    request = payload or DiagnosticsExportRequest()
    return service.export_bundle(
        runtime_snapshot=request.runtime_snapshot,
        runtime_logs=request.runtime_logs,
    )

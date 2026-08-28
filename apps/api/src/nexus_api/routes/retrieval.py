from __future__ import annotations

from fastapi import APIRouter
from nexus_core.retrieval.schemas import (
    RetrievalBenchmarkRequest,
    RetrievalBenchmarkResponse,
    RetrievalRequest,
    RetrievalResponse,
)

from nexus_api.dependencies import RetrievalServiceDependency

router = APIRouter(prefix="/api/v1/retrieval", tags=["retrieval"])


@router.post("/query", response_model=RetrievalResponse)
async def retrieve(
    payload: RetrievalRequest,
    service: RetrievalServiceDependency,
) -> RetrievalResponse:
    return await service.retrieve(payload)


@router.post("/benchmark", response_model=RetrievalBenchmarkResponse)
async def benchmark(
    payload: RetrievalBenchmarkRequest,
    service: RetrievalServiceDependency,
) -> RetrievalBenchmarkResponse:
    return await service.benchmark(payload)

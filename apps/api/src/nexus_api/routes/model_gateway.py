from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from nexus_core.model_gateway.schemas import (
    EmbeddingRead,
    EmbeddingRequest,
    GenerationRead,
    GenerationRequest,
)

from nexus_api.dependencies import ModelServiceDependency

router = APIRouter(prefix="/api/v1/model-gateway", tags=["model-gateway"])


@router.post("/generate", response_model=GenerationRead)
async def generate(payload: GenerationRequest, service: ModelServiceDependency) -> GenerationRead:
    return await service.generate(payload)


@router.post("/embeddings", response_model=EmbeddingRead)
async def embeddings(payload: EmbeddingRequest, service: ModelServiceDependency) -> EmbeddingRead:
    return await service.embed(payload.model_id, payload.inputs)


@router.post("/stream")
async def stream(payload: GenerationRequest, service: ModelServiceDependency) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        # NDJSON gives the Rust bridge a simple framing contract. Provider-specific SSE never leaks
        # beyond the gateway adapter boundary.
        async with aclosing(service.stream(payload)) as model_events:
            async for event in model_events:
                yield f"{event.model_dump_json()}\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")

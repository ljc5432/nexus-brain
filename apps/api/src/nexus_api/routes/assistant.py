from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter, Response, status
from fastapi.responses import StreamingResponse
from nexus_core.assistant.schemas import (
    AssistantMessageRequest,
    ConversationCreate,
    ConversationList,
    ConversationRead,
    ConversationThreadRead,
    ConversationUpdate,
)

from nexus_api.dependencies import AssistantServiceDependency

router = APIRouter(prefix="/api/v1/conversations", tags=["assistant"])


@router.get("", response_model=ConversationList)
def list_conversations(
    workspace_id: str,
    service: AssistantServiceDependency,
) -> ConversationList:
    return service.list_conversations(workspace_id)


@router.post("", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreate,
    service: AssistantServiceDependency,
) -> ConversationRead:
    return service.create_conversation(payload)


@router.get("/{conversation_id}", response_model=ConversationThreadRead)
def get_conversation(
    conversation_id: str,
    service: AssistantServiceDependency,
) -> ConversationThreadRead:
    return service.get_thread(conversation_id)


@router.patch("/{conversation_id}", response_model=ConversationRead)
def update_conversation(
    conversation_id: str,
    payload: ConversationUpdate,
    service: AssistantServiceDependency,
) -> ConversationRead:
    return service.update_conversation(conversation_id, payload)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_conversation(
    conversation_id: str,
    service: AssistantServiceDependency,
) -> Response:
    service.archive_conversation(conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: str,
    payload: AssistantMessageRequest,
    service: AssistantServiceDependency,
) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        # Same NDJSON framing as ModelGateway. The Tauri bridge forwards events incrementally
        # without exposing the dynamic API port/runtime token to Vue.
        async with aclosing(service.stream_message(conversation_id, payload)) as model_events:
            async for event in model_events:
                yield f"{event.model_dump_json()}\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")

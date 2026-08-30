from __future__ import annotations

import json

from pydantic import BaseModel

from nexus_core.action.contracts import ToolInvocationContext
from nexus_core.action.schemas import (
    WorkspaceDocumentSummary,
    WorkspaceListInput,
    WorkspaceListOutput,
    WorkspaceReadChunk,
    WorkspaceReadInput,
    WorkspaceReadOutput,
    WorkspaceSearchInput,
)
from nexus_core.errors import ApiError
from nexus_core.knowledge.repository import DocumentChunkRepository, DocumentRepository
from nexus_core.storage.models import WorkspaceModel


class WorkspaceListTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        args = WorkspaceListInput.model_validate(payload)
        _require_workspace(context, context.workspace_id)
        documents = DocumentRepository(context.session).list_for_workspace(context.workspace_id)
        return WorkspaceListOutput(
            workspace_id=context.workspace_id,
            documents=[
                WorkspaceDocumentSummary(
                    document_id=document.id,
                    title=document.title,
                    media_type=document.media_type,
                    status=document.status,
                    chunk_count=document.chunk_count,
                    created_at=document.created_at,
                )
                for document in documents[: args.limit]
            ],
        )


class WorkspaceReadTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        args = WorkspaceReadInput.model_validate(payload)
        _require_workspace(context, context.workspace_id)
        documents = DocumentRepository(context.session)
        document = documents.get(args.document_id)
        if (
            document is None
            or document.workspace_id != context.workspace_id
            or document.archived_at is not None
            or document.status != "ready"
        ):
            raise ApiError(
                code="WORKSPACE_DOCUMENT_NOT_FOUND",
                message="The requested ready document does not exist in this workspace.",
                status_code=404,
            )

        chunks = DocumentChunkRepository(context.session).list_for_document(document.id)
        if args.chunk_index is not None:
            chunks = [chunk for chunk in chunks if chunk.chunk_index == args.chunk_index]
            if not chunks:
                raise ApiError(
                    code="WORKSPACE_CHUNK_NOT_FOUND",
                    message="The requested chunk does not exist in this document.",
                    status_code=404,
                )

        selected: list[WorkspaceReadChunk] = []
        total_chars = 0
        truncated = False
        for chunk in chunks:
            remaining = args.max_chars - total_chars
            if remaining <= 0:
                truncated = True
                break
            text = chunk.text
            if len(text) > remaining:
                text = text[:remaining]
                truncated = True
            selected.append(
                WorkspaceReadChunk(
                    chunk_id=chunk.id,
                    chunk_index=chunk.chunk_index,
                    text=text,
                    metadata=_safe_metadata(chunk.metadata_json),
                )
            )
            total_chars += len(text)
            if len(text) < len(chunk.text):
                break

        return WorkspaceReadOutput(
            workspace_id=context.workspace_id,
            document_id=document.id,
            title=document.title,
            chunks=selected,
            total_chars=total_chars,
            truncated=truncated,
        )


class WorkspaceSearchTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        args = WorkspaceSearchInput.model_validate(payload)
        _require_workspace(context, context.workspace_id)
        if context.search_backend is None:
            raise ApiError(
                code="TOOL_RUNTIME_UNAVAILABLE",
                message="Workspace search runtime is not configured for this tool execution.",
                status_code=503,
            )
        result = await context.search_backend.search(
            workspace_id=context.workspace_id,
            query=args.query,
            top_k=args.top_k,
        )
        if result.workspace_id != context.workspace_id:
            raise ApiError(
                code="TOOL_WORKSPACE_PROVENANCE_INVALID",
                message="Workspace search returned results for a different workspace.",
                status_code=500,
            )
        return result


def _require_workspace(context: ToolInvocationContext, workspace_id: str) -> None:
    workspace = context.session.get(WorkspaceModel, workspace_id)
    if workspace is None or workspace.archived_at is not None:
        raise ApiError(
            code="WORKSPACE_NOT_FOUND",
            message="The workspace does not exist or is archived.",
            status_code=404,
        )


def _safe_metadata(raw: str | None) -> dict[str, object]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(key): value for key, value in parsed.items()}

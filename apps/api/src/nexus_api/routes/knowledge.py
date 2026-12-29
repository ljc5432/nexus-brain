from __future__ import annotations

from functools import partial
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile, status
from nexus_core.concurrency import run_sync_joined
from nexus_core.knowledge.schemas import (
    ChunkList,
    DocumentInspectorRead,
    DocumentList,
    DocumentRead,
    IngestionJobList,
    IngestionJobRead,
    KnowledgeStatusRead,
    UploadPolicyRead,
)

from nexus_api.dependencies import KnowledgeServiceDependency

router = APIRouter(prefix="/api/v1", tags=["knowledge"])


@router.get("/knowledge/upload-policy", response_model=UploadPolicyRead)
def upload_policy(service: KnowledgeServiceDependency) -> UploadPolicyRead:
    return service.upload_policy()


@router.get("/knowledge/status", response_model=KnowledgeStatusRead)
def knowledge_status(
    service: KnowledgeServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> KnowledgeStatusRead:
    return service.status(workspace_id)


@router.get("/documents", response_model=DocumentList)
def list_documents(
    service: KnowledgeServiceDependency,
    workspace_id: str = Query(min_length=1),
    include_archived: bool = Query(default=False),
) -> DocumentList:
    return DocumentList(
        items=service.list_documents(workspace_id, include_archived=include_archived)
    )


@router.post(
    "/documents/upload",
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    service: KnowledgeServiceDependency,
    workspace_id: Annotated[str, Form(min_length=1)],
    file: Annotated[UploadFile, File()],
) -> dict[str, DocumentRead | IngestionJobRead]:
    # Read one byte beyond the configured limit so oversized uploads are rejected deterministically.
    content = await file.read(service.max_upload_bytes + 1)
    document, job = await run_sync_joined(
        partial(
            service.upload_document,
            workspace_id=workspace_id,
            filename=file.filename,
            media_type=file.content_type,
            content=content,
        )
    )
    return {"document": document, "job": job}


@router.get("/documents/{document_id}", response_model=DocumentRead)
def get_document(document_id: str, service: KnowledgeServiceDependency) -> DocumentRead:
    return service.get_document(document_id)


@router.get("/documents/{document_id}/chunks", response_model=ChunkList)
def list_document_chunks(document_id: str, service: KnowledgeServiceDependency) -> ChunkList:
    return ChunkList(items=service.list_chunks(document_id))


@router.get("/documents/{document_id}/inspector", response_model=DocumentInspectorRead)
def inspect_document(
    document_id: str,
    service: KnowledgeServiceDependency,
) -> DocumentInspectorRead:
    return service.inspect_document(document_id)


@router.delete(
    "/documents/{document_id}",
    response_model=IngestionJobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def delete_document(document_id: str, service: KnowledgeServiceDependency) -> IngestionJobRead:
    return service.request_delete(document_id)


@router.get("/ingestion-jobs", response_model=IngestionJobList)
def list_ingestion_jobs(
    service: KnowledgeServiceDependency,
    workspace_id: str = Query(min_length=1),
    document_id: str | None = Query(default=None),
) -> IngestionJobList:
    return IngestionJobList(items=service.list_jobs(workspace_id, document_id=document_id))


@router.post("/ingestion-jobs/{job_id}/retry", response_model=IngestionJobRead)
def retry_ingestion_job(job_id: str, service: KnowledgeServiceDependency) -> IngestionJobRead:
    return service.retry_job(job_id)

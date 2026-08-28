from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from nexus_core.knowledge.document_ir import DocumentIR
from nexus_core.knowledge.quality import IngestionQualityReport

DocumentStatus = Literal[
    "pending",
    "processing",
    "ready",
    "failed",
    "delete_pending",
    "archived",
]
JobType = Literal["ingest", "delete"]
JobStatus = Literal["pending", "running", "succeeded", "failed"]
JobStage = Literal[
    "queued",
    "starting",
    "parsing",
    "chunking",
    "embedding",
    "indexing",
    "finalizing",
    "cleanup",
    "completed",
]


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    title: str
    original_filename: str
    media_type: str
    content_hash: str
    file_size: int
    status: DocumentStatus
    chunk_count: int
    embedding_model_id: str | None
    qdrant_collection: str | None
    embedding_dimensions: int | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class DocumentList(BaseModel):
    items: list[DocumentRead]


class ChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    document_id: str
    workspace_id: str
    chunk_index: int
    text: str
    content_hash: str
    char_count: int
    metadata_json: str | None
    created_at: datetime
    updated_at: datetime


class ChunkList(BaseModel):
    items: list[ChunkRead]


class IngestionJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    document_id: str
    job_type: JobType
    status: JobStatus
    stage: JobStage
    attempts: int
    max_attempts: int
    progress: int
    error_code: str | None
    error_message: str | None
    available_at: datetime
    locked_at: datetime | None
    lock_owner: str | None
    created_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None


class IngestionJobList(BaseModel):
    items: list[IngestionJobRead]


class KnowledgeStatusRead(BaseModel):
    workspace_id: str
    documents_total: int
    documents_ready: int
    jobs_pending: int
    jobs_running: int
    jobs_failed: int
    default_embedding_model_id: str | None


class UploadPolicyRead(BaseModel):
    allowed_extensions: list[str]
    max_upload_bytes: int = Field(gt=0)


class DocumentInspectorOverviewRead(BaseModel):
    document_id: str
    workspace_id: str
    title: str
    original_filename: str
    media_type: str
    status: DocumentStatus
    parser_id: str
    document_ir_schema: str
    chunk_plan_schema: str
    chunk_strategy: str
    chunk_count: int
    indexed_chunk_count: int
    embedding_model_id: str | None
    embedding_dimensions: int | None
    page_count: int
    sheet_count: int
    ocr_used: bool
    ingestion_duration_ms: int | None = Field(default=None, ge=0)


class DocumentInspectorRead(BaseModel):
    overview: DocumentInspectorOverviewRead
    structure: DocumentIR
    chunk_plan: dict[str, object]
    quality: IngestionQualityReport

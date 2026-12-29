from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_core.concurrency import CapacityError, FileSlots
from nexus_core.errors import ApiError
from nexus_core.knowledge.document_ir import DocumentIR
from nexus_core.knowledge.file_storage import ALLOWED_EXTENSIONS, KnowledgeFileStorage
from nexus_core.knowledge.quality import (
    QUALITY_REPORT_SCHEMA_VERSION,
    IngestionQualityReport,
    evaluate_ingestion_quality_from_payload,
)
from nexus_core.knowledge.repository import (
    DocumentChunkRepository,
    DocumentFileRepository,
    DocumentRepository,
    IngestionJobRepository,
)
from nexus_core.knowledge.schemas import (
    ChunkRead,
    DocumentInspectorOverviewRead,
    DocumentInspectorRead,
    DocumentRead,
    DocumentStatus,
    IngestionJobRead,
    KnowledgeStatusRead,
    UploadPolicyRead,
)
from nexus_core.storage.models import (
    DocumentFileModel,
    DocumentModel,
    IngestionJobModel,
    ModelSettingsModel,
    WorkspaceModel,
    utc_now,
)


class KnowledgeService:
    """API-side document registration and durable-job orchestration."""

    def __init__(
        self,
        session: Session,
        *,
        files_root: Path,
        max_upload_bytes: int,
        max_backlog: int = 64,
    ) -> None:
        self.session = session
        self.files = KnowledgeFileStorage(files_root, max_upload_bytes=max_upload_bytes)
        self.documents = DocumentRepository(session)
        self.document_files = DocumentFileRepository(session)
        self.chunks = DocumentChunkRepository(session)
        self.jobs = IngestionJobRepository(session)
        self.max_upload_bytes = max_upload_bytes
        self.max_backlog = max_backlog
        self.admission = FileSlots(files_root.parent / "runtime" / "concurrency")

    @contextmanager
    def _job_capacity(self) -> Iterator[None]:
        try:
            with self.admission.hold("ingestion-producers", timeout=1.0):
                count = (
                    self.session.scalar(
                        select(func.count())
                        .select_from(IngestionJobModel)
                        .where(IngestionJobModel.status.in_(["pending", "running"]))
                    )
                    or 0
                )
                if count >= self.max_backlog:
                    raise CapacityError("ingestion backlog full")
                yield
        except CapacityError as error:
            self.session.rollback()
            raise ApiError(
                code="INGESTION_BUSY",
                message="The import queue is full. Try again after current imports finish.",
                status_code=429,
                details={"retryable": True, "retry_after_seconds": 1},
            ) from error

    def upload_policy(self) -> UploadPolicyRead:
        return UploadPolicyRead(
            allowed_extensions=sorted(ALLOWED_EXTENSIONS),
            max_upload_bytes=self.max_upload_bytes,
        )

    def list_documents(
        self,
        workspace_id: str,
        *,
        include_archived: bool = False,
    ) -> list[DocumentRead]:
        self._require_workspace(workspace_id)
        items = self.documents.list_for_workspace(workspace_id, include_archived=include_archived)
        return [DocumentRead.model_validate(item) for item in items]

    def get_document(self, document_id: str) -> DocumentRead:
        return DocumentRead.model_validate(self._require_document(document_id))

    def list_chunks(self, document_id: str) -> list[ChunkRead]:
        self._require_document(document_id)
        items = self.chunks.list_for_document(document_id)
        return [ChunkRead.model_validate(item) for item in items]

    def inspect_document(self, document_id: str) -> DocumentInspectorRead:
        document = self._require_document(document_id)
        try:
            document_ir = DocumentIR.model_validate_json(
                self.files.read_document_ir(
                    workspace_id=document.workspace_id,
                    document_id=document.id,
                )
            )
            chunk_plan_payload = json.loads(
                self.files.read_chunk_plan(
                    workspace_id=document.workspace_id,
                    document_id=document.id,
                )
            )
        except FileNotFoundError as error:
            raise ApiError(
                code="DOCUMENT_INSPECTOR_UNAVAILABLE",
                message=(
                    "Document intelligence artifacts are unavailable. Re-import the document "
                    "with the current S4.5 pipeline."
                ),
                status_code=409,
            ) from error
        except (ValueError, json.JSONDecodeError) as error:
            raise ApiError(
                code="DOCUMENT_INSPECTOR_CORRUPT",
                message="Stored document intelligence artifacts could not be read safely.",
                status_code=500,
            ) from error

        if not isinstance(chunk_plan_payload, dict):
            raise ApiError(
                code="DOCUMENT_INSPECTOR_CORRUPT",
                message="Stored chunk-plan data is not a valid object.",
                status_code=500,
            )

        try:
            quality = IngestionQualityReport.model_validate_json(
                self.files.read_quality_report(
                    workspace_id=document.workspace_id,
                    document_id=document.id,
                )
            )
            if quality.schema_version != QUALITY_REPORT_SCHEMA_VERSION:
                quality = evaluate_ingestion_quality_from_payload(
                    document_ir,
                    chunk_plan_payload,
                )
        except FileNotFoundError:
            # S4.5 artifacts produced before NB2-DOC-07 already persist deterministic chunk
            # metrics. Reconstruct the report in-memory so existing Phase-3 documents remain
            # inspectable without rewriting history during a GET request.
            quality = evaluate_ingestion_quality_from_payload(document_ir, chunk_plan_payload)
        except ValueError as error:
            raise ApiError(
                code="DOCUMENT_INSPECTOR_CORRUPT",
                message="Stored ingestion-quality data could not be read safely.",
                status_code=500,
            ) from error

        jobs = self.jobs.list_for_workspace(document.workspace_id, document_id=document.id)
        latest_ingest = next((item for item in jobs if item.job_type == "ingest"), None)
        ingestion_duration_ms: int | None = None
        if latest_ingest is not None and latest_ingest.started_at is not None:
            finished_at = latest_ingest.completed_at or latest_ingest.updated_at
            ingestion_duration_ms = max(
                0,
                round((finished_at - latest_ingest.started_at).total_seconds() * 1000),
            )

        return DocumentInspectorRead(
            overview=DocumentInspectorOverviewRead(
                document_id=document.id,
                workspace_id=document.workspace_id,
                title=document.title,
                original_filename=document.original_filename,
                media_type=document.media_type,
                status=cast(DocumentStatus, document.status),
                parser_id=document_ir.parser_id,
                document_ir_schema=document_ir.schema_version,
                chunk_plan_schema=str(
                    chunk_plan_payload.get("schema_version") or "nexus-chunk-plan/v1"
                ),
                chunk_strategy=str(chunk_plan_payload.get("strategy_id") or "structure-aware-v2"),
                chunk_count=quality.chunking.chunk_count,
                indexed_chunk_count=document.chunk_count,
                embedding_model_id=document.embedding_model_id,
                embedding_dimensions=document.embedding_dimensions,
                page_count=quality.parsing.page_count,
                sheet_count=quality.parsing.sheet_count,
                ocr_used=quality.ocr.used,
                ingestion_duration_ms=ingestion_duration_ms,
            ),
            structure=document_ir,
            chunk_plan=chunk_plan_payload,
            quality=quality,
        )

    def list_jobs(
        self,
        workspace_id: str,
        *,
        document_id: str | None = None,
    ) -> list[IngestionJobRead]:
        self._require_workspace(workspace_id)
        if document_id is not None:
            document = self._require_document(document_id)
            if document.workspace_id != workspace_id:
                raise ApiError(
                    code="DOCUMENT_WORKSPACE_MISMATCH",
                    message="The document does not belong to this workspace.",
                    status_code=409,
                )
        return [
            IngestionJobRead.model_validate(item)
            for item in self.jobs.list_for_workspace(workspace_id, document_id=document_id)
        ]

    def upload_document(
        self,
        *,
        workspace_id: str,
        filename: str | None,
        media_type: str | None,
        content: bytes,
    ) -> tuple[DocumentRead, IngestionJobRead]:
        with self._job_capacity():
            self._require_workspace(workspace_id)
            cleaned_name, normalized_media_type = self.files.validate_upload(
                filename, media_type, content
            )
            content_hash = hashlib.sha256(content).hexdigest()
            existing = self.documents.find_active_by_hash(workspace_id, content_hash)
            if existing is not None:
                raise ApiError(
                    code="DOCUMENT_DUPLICATE",
                    message="This file is already present in the workspace.",
                    status_code=409,
                    details={"document_id": existing.id},
                )

            now = utc_now()
            document_id = str(uuid4())
            title = Path(cleaned_name).stem.strip()[:240] or cleaned_name[:240]
            stored = self.files.store(
                workspace_id=workspace_id,
                document_id=document_id,
                filename=cleaned_name,
                media_type=normalized_media_type,
                content=content,
            )
            document = DocumentModel(
                id=document_id,
                workspace_id=workspace_id,
                title=title,
                original_filename=stored.original_filename,
                media_type=stored.media_type,
                content_hash=content_hash,
                file_size=stored.size,
                status="pending",
                chunk_count=0,
                embedding_model_id=None,
                qdrant_collection=None,
                embedding_dimensions=None,
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
            file_record = DocumentFileModel(
                id=str(uuid4()),
                document_id=document_id,
                storage_relpath=stored.relative_path,
                checksum=stored.checksum,
                file_size=stored.size,
                created_at=now,
            )
            job = self._new_job(document, job_type="ingest", now=now)
            self.documents.add(document)
            try:
                # Flush the parent before child rows. ORM relationships are intentionally
                # absent, so explicit ordering is required with SQLite foreign_keys=ON.
                self.session.flush()
                self.document_files.add(file_record)
                self.jobs.add(job)
                self.session.commit()
            except IntegrityError as error:
                self.session.rollback()
                self.files.delete(stored.relative_path)
                raise ApiError(
                    code="DOCUMENT_DUPLICATE",
                    message="This file is already present in the workspace.",
                    status_code=409,
                ) from error
            except Exception:
                # The database is the source of truth. If registration fails after the atomic file
                # write, remove that unreferenced file so AppData cannot accumulate orphan uploads.
                self.session.rollback()
                self.files.delete(stored.relative_path)
                raise
            return DocumentRead.model_validate(document), IngestionJobRead.model_validate(job)

    def request_delete(self, document_id: str) -> IngestionJobRead:
        with self._job_capacity():
            document = self._require_document(document_id)
            if document.archived_at is not None:
                raise ApiError(
                    code="DOCUMENT_ARCHIVED",
                    message="The document is already archived.",
                    status_code=409,
                )
            active_jobs = self.jobs.active_for_document(document_id)
            if active_jobs:
                raise ApiError(
                    code="DOCUMENT_JOB_ACTIVE",
                    message="Wait for the current document job to finish before removing it.",
                    status_code=409,
                )
            now = utc_now()
            document.status = "delete_pending"
            document.updated_at = now
            job = self._new_job(document, job_type="delete", now=now)
            self.jobs.add(job)
            self.session.commit()
            return IngestionJobRead.model_validate(job)

    def retry_job(self, job_id: str) -> IngestionJobRead:
        with self._job_capacity():
            job = self.jobs.get(job_id)
            if job is None:
                raise ApiError(
                    code="INGESTION_JOB_NOT_FOUND",
                    message="Ingestion job does not exist.",
                    status_code=404,
                )
            if job.status != "failed":
                raise ApiError(
                    code="INGESTION_JOB_NOT_FAILED",
                    message="Only failed jobs can be retried manually.",
                    status_code=409,
                )
            document = self._require_document(job.document_id)
            now = utc_now()
            job.status = "pending"
            job.stage = "queued"
            job.attempts = 0
            job.progress = 0
            job.error_code = None
            job.error_message = None
            job.available_at = now
            job.locked_at = None
            job.lock_owner = None
            job.completed_at = None
            job.updated_at = now
            document.status = "delete_pending" if job.job_type == "delete" else "pending"
            document.updated_at = now
            self.session.commit()
            return IngestionJobRead.model_validate(job)

    def status(self, workspace_id: str) -> KnowledgeStatusRead:
        self._require_workspace(workspace_id)
        documents_total = self._count_documents(workspace_id)
        documents_ready = self._count_documents(workspace_id, status="ready")
        jobs_pending = self._count_jobs(workspace_id, "pending")
        jobs_running = self._count_jobs(workspace_id, "running")
        jobs_failed = self._count_jobs(workspace_id, "failed")
        settings = self.session.get(ModelSettingsModel, 1)
        return KnowledgeStatusRead(
            workspace_id=workspace_id,
            documents_total=documents_total,
            documents_ready=documents_ready,
            jobs_pending=jobs_pending,
            jobs_running=jobs_running,
            jobs_failed=jobs_failed,
            default_embedding_model_id=(
                settings.default_embedding_model_id if settings is not None else None
            ),
        )

    @staticmethod
    def _new_job(
        document: DocumentModel,
        *,
        job_type: str,
        now: datetime,
    ) -> IngestionJobModel:
        # ``now`` comes from the caller so document + job timestamps are coherent.
        return IngestionJobModel(
            id=str(uuid4()),
            workspace_id=document.workspace_id,
            document_id=document.id,
            job_type=job_type,
            status="pending",
            stage="queued",
            attempts=0,
            max_attempts=3,
            progress=0,
            error_code=None,
            error_message=None,
            available_at=now,
            locked_at=None,
            lock_owner=None,
            created_at=now,
            started_at=None,
            updated_at=now,
            completed_at=None,
        )

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.session.get(WorkspaceModel, workspace_id)
        if workspace is None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="Workspace does not exist.",
                status_code=404,
            )
        if workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_ARCHIVED",
                message="Archived workspaces cannot ingest documents.",
                status_code=409,
            )
        return workspace

    def _require_document(self, document_id: str) -> DocumentModel:
        document = self.documents.get(document_id)
        if document is None:
            raise ApiError(
                code="DOCUMENT_NOT_FOUND",
                message="Document does not exist.",
                status_code=404,
            )
        return document

    def _count_documents(self, workspace_id: str, *, status: str | None = None) -> int:
        statement = (
            select(func.count())
            .select_from(DocumentModel)
            .where(
                DocumentModel.workspace_id == workspace_id,
                DocumentModel.archived_at.is_(None),
            )
        )
        if status is not None:
            statement = statement.where(DocumentModel.status == status)
        return int(self.session.scalar(statement) or 0)

    def _count_jobs(self, workspace_id: str, status: str) -> int:
        statement = (
            select(func.count())
            .select_from(IngestionJobModel)
            .where(
                IngestionJobModel.workspace_id == workspace_id,
                IngestionJobModel.status == status,
            )
        )
        return int(self.session.scalar(statement) or 0)

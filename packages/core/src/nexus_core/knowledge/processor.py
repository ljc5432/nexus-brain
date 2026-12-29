from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from time import perf_counter
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy.orm import Session

from nexus_core.concurrency import run_sync_joined
from nexus_core.errors import ApiError
from nexus_core.knowledge.document_ir import DocumentIR
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.file_storage import KnowledgeFileStorage
from nexus_core.knowledge.quality import evaluate_ingestion_quality
from nexus_core.knowledge.repository import (
    DocumentChunkRepository,
    DocumentFileRepository,
    DocumentRepository,
    IngestionJobRepository,
    JobAttemptRepository,
)
from nexus_core.knowledge.structured_chunker import (
    ChunkPlan,
    StructuredChunk,
    build_chunk_plan,
)
from nexus_core.knowledge.vector_index import VectorIndex, VectorPoint, collection_name_for_model
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.model_gateway.service import ModelService
from nexus_core.observability import record_event
from nexus_core.request_context import (
    bind_operation_id,
    bind_run_id,
    bind_trace_id,
    reset_operation_id,
    reset_run_id,
    reset_trace_id,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    DocumentChunkModel,
    IngestionJobAttemptModel,
    IngestionJobModel,
    ModelSettingsModel,
    utc_now,
)


@dataclass(frozen=True, slots=True)
class ProcessorConfig:
    chunk_size_chars: int
    chunk_overlap_chars: int
    embedding_batch_size: int
    max_upload_bytes: int


class IngestionProcessor:
    """Consume durable ingestion jobs from SQLite and update the rebuildable vector index."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        files_root: Path,
        model_runtime: ModelGatewayRuntime,
        vector_index: VectorIndex,
        config: ProcessorConfig,
    ) -> None:
        self.storage = storage
        self.files = KnowledgeFileStorage(files_root, max_upload_bytes=config.max_upload_bytes)
        self.model_runtime = model_runtime
        self.vector_index = vector_index
        self.config = config
        self._preparation_lock = asyncio.Lock()

    def recover_interrupted_jobs(self) -> int:
        """Move jobs left RUNNING by a terminated worker back to the durable queue."""

        now = utc_now()
        recovered = 0
        with self.storage.session() as session:
            jobs = IngestionJobRepository(session)
            attempts = JobAttemptRepository(session)
            for job in jobs.running():
                attempt = attempts.active_for_job(job.id)
                if attempt is not None:
                    attempt.finished_at = now
                    attempt.error_code = "JOB_INTERRUPTED"
                    attempt.error_summary = "Worker stopped before the attempt completed."
                    attempt.stage = job.stage
                job.status = "pending"
                job.stage = "queued"
                # A desktop/worker interruption is infrastructure recovery, not a provider retry.
                # Return this attempt to the current retry-cycle budget while keeping its immutable
                # history row below, so restart recovery cannot exhaust max_attempts by itself.
                job.attempts = max(job.attempts - 1, 0)
                job.progress = 0
                job.error_code = "JOB_INTERRUPTED"
                job.error_message = (
                    "The previous worker stopped; the job will resume automatically."
                )
                job.available_at = now
                job.locked_at = None
                job.lock_owner = None
                job.updated_at = now
                recovered += 1
            session.commit()
        return recovered

    async def run_once(self, *, worker_id: str) -> bool:
        now = utc_now()
        with self.storage.session() as session:
            job = IngestionJobRepository(session).claim_next(worker_id=worker_id, now=now)
            if job is None:
                return False
            job_id = job.id
            document_id = job.document_id
            job_type = job.job_type
            document = DocumentRepository(session).get(job.document_id)
            workspace_id = document.workspace_id if document is not None else None
            attempt_no = JobAttemptRepository(session).next_attempt_no(job.id)
            attempt = IngestionJobAttemptModel(
                id=str(uuid4()),
                job_id=job.id,
                attempt_no=attempt_no,
                stage="starting",
                started_at=now,
                finished_at=None,
                error_code=None,
                error_summary=None,
            )
            JobAttemptRepository(session).add(attempt)
            session.commit()

        started = perf_counter()
        run_token = bind_run_id(job_id)
        trace_token = bind_trace_id(job_id)
        operation_token = bind_operation_id(job_id)
        error_code: str | None = None
        retryable: bool | None = None
        record_event(
            "ingestion.started",
            component="ingestion",
            workspace_id=workspace_id,
            document_id=document_id,
            job_id=job_id,
            operation_id=job_id,
            attributes={"job_type": job_type, "attempt_no": attempt_no},
        )
        try:
            if job_type == "ingest":
                await self._process_ingest(job_id)
            elif job_type == "delete":
                await self._process_delete(job_id)
            else:
                raise IngestionError(
                    code="INGESTION_JOB_TYPE_INVALID",
                    message="The durable job has an unsupported type.",
                )
        except IngestionError as error:
            error_code = error.code
            retryable = error.retryable
            await self._fail_job(job_id, error)
        except ApiError as error:
            error_code = error.code
            retryable = bool(error.details and error.details.get("retryable"))
            await self._fail_job(
                job_id,
                IngestionError(
                    code=error.code,
                    message=error.message,
                    retryable=retryable,
                ),
            )
        except Exception:
            error_code = "INGESTION_INTERNAL_ERROR"
            retryable = True
            await self._fail_job(
                job_id,
                IngestionError(
                    code=error_code,
                    message="The ingestion worker encountered an internal error.",
                    retryable=True,
                ),
            )
        finally:
            record_event(
                "ingestion.failed" if error_code else "ingestion.completed",
                component="ingestion",
                status="failed" if error_code else "ok",
                duration_ms=_elapsed_ms(started),
                metric="ingestion",
                error_code=error_code,
                retryable=retryable,
                workspace_id=workspace_id,
                document_id=document_id,
                job_id=job_id,
                operation_id=job_id,
                attributes={"job_type": job_type, "attempt_no": attempt_no},
            )
            reset_operation_id(operation_token)
            reset_trace_id(trace_token)
            reset_run_id(run_token)
        return True

    def _prepare_ingest(self, job_id: str) -> tuple[str, str, str, str, list[DocumentChunkModel]]:
        self._set_stage(job_id, "parsing", 10)
        with self.storage.session() as session:
            job = self._require_job(session, job_id)
            document = DocumentRepository(session).get(job.document_id)
            if document is None or document.archived_at is not None:
                raise IngestionError(
                    code="DOCUMENT_NOT_FOUND",
                    message="The document no longer exists for ingestion.",
                )
            file_record = DocumentFileRepository(session).get_for_document(document.id)
            if file_record is None:
                raise IngestionError(
                    code="DOCUMENT_FILE_MISSING",
                    message="The stored source file record is missing.",
                )
            document.status = "processing"
            document.updated_at = utc_now()
            filename = document.original_filename
            workspace_id = document.workspace_id
            document_id = document.id
            relative_path = file_record.storage_relpath
            session.commit()

        try:
            content = self.files.read(relative_path)
        except FileNotFoundError as error:
            raise IngestionError(
                code="DOCUMENT_FILE_MISSING",
                message="The stored source file cannot be found.",
            ) from error

        # Import here so parser initialization is paid only by actual ingestion jobs.
        from nexus_core.knowledge.parser import parse_document_ir

        parsing_started = perf_counter()
        document_ir = parse_document_ir(filename, content)
        parsing_ms = round((perf_counter() - parsing_started) * 1000)
        record_event(
            "ingestion.parsing.completed",
            component="ingestion",
            duration_ms=parsing_ms,
            metric="ingestion.parsing",
            workspace_id=workspace_id,
            document_id=document_id,
            job_id=job_id,
            attributes={"parser_id": document_ir.parser_id},
        )
        self.files.store_document_ir(
            workspace_id=workspace_id,
            document_id=document_id,
            payload=document_ir.model_dump_json(indent=2),
        )
        self._set_stage(job_id, "chunking", 25)
        chunking_started = perf_counter()
        chunk_plan = build_chunk_plan(
            document_ir,
            chunk_size=self.config.chunk_size_chars,
            overlap=self.config.chunk_overlap_chars,
        )
        chunking_ms = round((perf_counter() - chunking_started) * 1000)
        record_event(
            "ingestion.chunking.completed",
            component="ingestion",
            duration_ms=chunking_ms,
            metric="ingestion.chunking",
            workspace_id=workspace_id,
            document_id=document_id,
            job_id=job_id,
            attributes={"chunk_count": len(chunk_plan.chunks)},
        )
        if not chunk_plan.chunks:
            raise IngestionError(
                code="DOCUMENT_HAS_NO_TEXT",
                message="No chunks could be produced from the document.",
            )
        self.files.store_chunk_plan(
            workspace_id=workspace_id,
            document_id=document_id,
            payload=json.dumps(chunk_plan.as_dict(), indent=2, sort_keys=True),
        )
        quality_report = evaluate_ingestion_quality(
            document_ir,
            chunk_plan,
            parsing_ms=parsing_ms,
            chunking_ms=chunking_ms,
        )
        self.files.store_quality_report(
            workspace_id=workspace_id,
            document_id=document_id,
            payload=quality_report.model_dump_json(indent=2),
        )

        model_id = self._default_embedding_model_id()
        collection = collection_name_for_model(model_id)
        chunk_models = self._persist_chunks(
            document_id=document_id,
            workspace_id=workspace_id,
            pieces=list(chunk_plan.chunks),
            embedding_model_id=model_id,
            document_ir=document_ir,
            chunk_plan=chunk_plan,
        )

        return workspace_id, document_id, model_id, collection, chunk_models

    async def _process_ingest(self, job_id: str) -> None:
        # Parser runtimes may not be thread safe. Serialize preparation, overlap model
        # and index I/O across bounded consumers, and keep health/research responsive.
        async with self._preparation_lock:
            prepared = await run_sync_joined(partial(self._prepare_ingest, job_id))
        workspace_id, document_id, model_id, collection, chunk_models = prepared
        self._set_stage(job_id, "embedding", 40)
        embedding_started = perf_counter()
        vectors: list[list[float]] = []
        for start in range(0, len(chunk_models), self.config.embedding_batch_size):
            batch = chunk_models[start : start + self.config.embedding_batch_size]
            with self.storage.session() as session:
                model_service = ModelService(session, self.model_runtime)
                result = await model_service.embed(model_id, [item.text for item in batch])
            if len(result.vectors) != len(batch):
                raise IngestionError(
                    code="EMBEDDING_COUNT_MISMATCH",
                    message="The embedding provider returned an unexpected number of vectors.",
                )
            vectors.extend(result.vectors)

        if not vectors or not vectors[0]:
            raise IngestionError(
                code="EMBEDDING_EMPTY",
                message="The embedding provider returned no usable vectors.",
            )
        dimensions = len(vectors[0])
        embedding_ms = _elapsed_ms(embedding_started)
        record_event(
            "ingestion.embedding.completed",
            component="ingestion",
            duration_ms=embedding_ms,
            metric="ingestion.embedding",
            workspace_id=workspace_id,
            document_id=document_id,
            job_id=job_id,
            attributes={
                "chunk_count": len(chunk_models),
                "vector_count": len(vectors),
                "dimensions": dimensions,
                "model_id": model_id,
            },
        )
        if any(len(vector) != dimensions for vector in vectors):
            raise IngestionError(
                code="EMBEDDING_DIMENSION_INCONSISTENT",
                message="The embedding provider returned inconsistent vector dimensions.",
            )

        self._set_stage(job_id, "indexing", 70)
        indexing_started = perf_counter()
        await self.vector_index.ensure_collection(collection, dimensions)
        points: list[VectorPoint] = []
        for chunk, vector in zip(chunk_models, vectors, strict=True):
            metadata = json.loads(chunk.metadata_json or "{}")
            points.append(
                VectorPoint(
                    id=chunk.id,
                    vector=vector,
                    payload={
                        "workspace_id": chunk.workspace_id,
                        "document_id": chunk.document_id,
                        "chunk_id": chunk.id,
                        "chunk_index": chunk.chunk_index,
                        "content_hash": chunk.content_hash,
                        "parent_key": metadata.get("parent_key"),
                        "heading_path": metadata.get("heading_path", []),
                        "pages": metadata.get("pages", []),
                        "sheets": metadata.get("sheets", []),
                        "cell_ranges": metadata.get("cell_ranges", []),
                    },
                )
            )
        for start in range(0, len(points), 64):
            await self.vector_index.upsert(collection, points[start : start + 64])
        record_event(
            "ingestion.indexing.completed",
            component="ingestion",
            duration_ms=_elapsed_ms(indexing_started),
            metric="ingestion.indexing",
            workspace_id=workspace_id,
            document_id=document_id,
            job_id=job_id,
            attributes={"point_count": len(points), "collection": collection},
        )

        self._set_stage(job_id, "finalizing", 95)
        now = utc_now()
        with self.storage.session() as session:
            job = self._require_job(session, job_id)
            document = DocumentRepository(session).get(job.document_id)
            if document is None:
                raise IngestionError(
                    code="DOCUMENT_NOT_FOUND",
                    message="Document disappeared during ingestion.",
                )
            document.status = "ready"
            document.chunk_count = len(chunk_models)
            document.embedding_model_id = model_id
            document.qdrant_collection = collection
            document.embedding_dimensions = dimensions
            document.updated_at = now
            self._complete_job(session, job, now)
            session.commit()

    async def _process_delete(self, job_id: str) -> None:
        self._set_stage(job_id, "cleanup", 30)
        with self.storage.session() as session:
            job = self._require_job(session, job_id)
            document = DocumentRepository(session).get(job.document_id)
            if document is None:
                raise IngestionError(code="DOCUMENT_NOT_FOUND", message="Document does not exist.")
            file_record = DocumentFileRepository(session).get_for_document(document.id)
            collection = document.qdrant_collection
            document_id = document.id
            workspace_id = document.workspace_id

        if collection:
            await self.vector_index.delete_document(collection, document_id)
        self.files.delete_document_ir(
            workspace_id=workspace_id,
            document_id=document_id,
        )
        self.files.delete_chunk_plan(
            workspace_id=workspace_id,
            document_id=document_id,
        )
        self.files.delete_quality_report(
            workspace_id=workspace_id,
            document_id=document_id,
        )
        if file_record is not None:
            self.files.delete(file_record.storage_relpath)

        now = utc_now()
        with self.storage.session() as session:
            job = self._require_job(session, job_id)
            document = DocumentRepository(session).get(job.document_id)
            if document is None:
                raise IngestionError(code="DOCUMENT_NOT_FOUND", message="Document does not exist.")
            chunks = DocumentChunkRepository(session)
            files = DocumentFileRepository(session)
            chunks.delete_for_document(document.id)
            file_record = files.get_for_document(document.id)
            if file_record is not None:
                files.delete(file_record)
            document.status = "archived"
            document.chunk_count = 0
            document.qdrant_collection = None
            document.embedding_dimensions = None
            document.embedding_model_id = None
            document.archived_at = now
            document.updated_at = now
            self._complete_job(session, job, now)
            session.commit()

    def _default_embedding_model_id(self) -> str:
        with self.storage.session() as session:
            settings = session.get(ModelSettingsModel, 1)
            if settings is None or settings.default_embedding_model_id is None:
                raise IngestionError(
                    code="EMBEDDING_MODEL_NOT_CONFIGURED",
                    message="Configure a default embedding model before ingesting documents.",
                )
            model_id = settings.default_embedding_model_id
            # ModelService performs the final enabled/provider/capability checks during embed().
            return model_id

    def _persist_chunks(
        self,
        *,
        document_id: str,
        workspace_id: str,
        pieces: list[StructuredChunk],
        embedding_model_id: str,
        document_ir: DocumentIR,
        chunk_plan: ChunkPlan,
    ) -> list[DocumentChunkModel]:
        now = utc_now()
        models = [
            DocumentChunkModel(
                id=str(uuid5(NAMESPACE_URL, f"nexus:{document_id}:chunk:{piece.index}")),
                document_id=document_id,
                workspace_id=workspace_id,
                chunk_index=piece.index,
                text=piece.text,
                content_hash=hashlib.sha256(piece.text.encode("utf-8")).hexdigest(),
                char_count=len(piece.text),
                metadata_json=json.dumps(
                    {
                        "source": "s4.5-phase2",
                        "chunk_index": piece.index,
                        "document_ir_schema": document_ir.schema_version,
                        "chunk_plan_schema": chunk_plan.schema_version,
                        "chunk_strategy": chunk_plan.strategy_id,
                        "parser_id": document_ir.parser_id,
                        "element_counts": document_ir.element_counts(),
                        "element_ids": list(piece.provenance.element_ids),
                        "element_orders": list(piece.provenance.element_orders),
                        "element_kinds": list(piece.provenance.element_kinds),
                        "pages": list(piece.provenance.pages),
                        "sheets": list(piece.provenance.sheets),
                        "cell_ranges": list(piece.provenance.cell_ranges),
                        "start_line": piece.provenance.start_line,
                        "end_line": piece.provenance.end_line,
                        "heading_path": list(piece.provenance.heading_path),
                        "context_element_ids": list(piece.provenance.context_element_ids),
                        "parent_key": piece.provenance.parent_key,
                        "split_element": piece.provenance.split_element,
                        "quality_heuristic_score": (chunk_plan.quality.heuristic_score),
                    },
                    sort_keys=True,
                ),
                created_at=now,
                updated_at=now,
            )
            for piece in pieces
        ]
        with self.storage.session() as session:
            document = DocumentRepository(session).get(document_id)
            if document is None:
                raise IngestionError(code="DOCUMENT_NOT_FOUND", message="Document does not exist.")
            DocumentChunkRepository(session).replace_for_document(document_id, models)
            document.chunk_count = len(models)
            document.embedding_model_id = embedding_model_id
            document.updated_at = now
            session.commit()
        return models

    def _set_stage(self, job_id: str, stage: str, progress: int) -> None:
        now = utc_now()
        with self.storage.session() as session:
            job = self._require_job(session, job_id)
            job.stage = stage
            job.progress = progress
            job.updated_at = now
            attempt = JobAttemptRepository(session).active_for_job(job_id)
            if attempt is not None:
                attempt.stage = stage
            session.commit()

    async def _fail_job(self, job_id: str, error: IngestionError) -> None:
        now = utc_now()
        with self.storage.session() as session:
            job = self._require_job(session, job_id)
            retry = error.retryable and job.attempts < job.max_attempts
            job.status = "pending" if retry else "failed"
            job.stage = "queued" if retry else job.stage
            job.progress = 0 if retry else job.progress
            job.error_code = error.code
            job.error_message = error.message
            job.locked_at = None
            job.lock_owner = None
            job.updated_at = now
            job.completed_at = None if retry else now
            if retry:
                delay_seconds = min(2 ** max(job.attempts - 1, 0), 60)
                job.available_at = now + timedelta(seconds=delay_seconds)

            attempt = JobAttemptRepository(session).active_for_job(job.id)
            if attempt is not None:
                attempt.stage = job.stage
                attempt.finished_at = now
                attempt.error_code = error.code
                attempt.error_summary = error.message

            document = DocumentRepository(session).get(job.document_id)
            if document is not None:
                if retry:
                    document.status = "delete_pending" if job.job_type == "delete" else "processing"
                else:
                    document.status = "failed"
                document.updated_at = now
                if not retry and job.job_type == "ingest":
                    DocumentChunkRepository(session).delete_for_document(document.id)
                    document.chunk_count = 0
            session.commit()

    @staticmethod
    def _complete_job(session: Session, job: IngestionJobModel, now: datetime) -> None:
        job.status = "succeeded"
        job.stage = "completed"
        job.progress = 100
        job.error_code = None
        job.error_message = None
        job.locked_at = None
        job.lock_owner = None
        job.updated_at = now
        job.completed_at = now
        attempt = JobAttemptRepository(session).active_for_job(job.id)
        if attempt is not None:
            attempt.stage = "completed"
            attempt.finished_at = now
            attempt.error_code = None
            attempt.error_summary = None

    @staticmethod
    def _require_job(session: Session, job_id: str) -> IngestionJobModel:
        job = IngestionJobRepository(session).get(job_id)
        if job is None:
            raise IngestionError(
                code="INGESTION_JOB_NOT_FOUND",
                message="Ingestion job does not exist.",
            )
        return job


def _elapsed_ms(started: float) -> int:
    return max(0, round((perf_counter() - started) * 1000))

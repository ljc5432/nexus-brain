from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
from nexus_core.knowledge.processor import IngestionProcessor, ProcessorConfig
from nexus_core.knowledge.service import KnowledgeService
from nexus_core.knowledge.vector_index import VectorPoint
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.model_gateway.schemas import (
    ModelCapabilities,
    ModelCreate,
    ModelSettingsUpdate,
    ProviderCreate,
)
from nexus_core.model_gateway.service import ModelService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import IngestionJobAttemptModel, IngestionJobModel, utc_now
from nexus_core.workspace.schemas import WorkspaceCreate
from nexus_core.workspace.service import WorkspaceService


class FakeVectorIndex:
    def __init__(self) -> None:
        self.collections: dict[str, int] = {}
        self.points: dict[str, dict[str, VectorPoint]] = {}
        self.deleted_documents: list[tuple[str, str]] = []

    async def ready(self) -> bool:
        return True

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        existing = self.collections.get(name)
        if existing is not None and existing != dimensions:
            raise AssertionError("dimension mismatch in fake index")
        self.collections[name] = dimensions

    async def upsert(self, name: str, points: list[VectorPoint]) -> None:
        collection = self.points.setdefault(name, {})
        for point in points:
            collection[point.id] = point

    async def delete_document(self, name: str, document_id: str) -> None:
        self.deleted_documents.append((name, document_id))
        collection = self.points.setdefault(name, {})
        to_remove = [
            point_id
            for point_id, point in collection.items()
            if point.payload.get("document_id") == document_id
        ]
        for point_id in to_remove:
            del collection[point_id]


def model_transport(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v1/embeddings":
        payload = request.read().decode("utf-8")
        inputs = json.loads(payload)["input"]
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": index, "embedding": [float(index), 0.25, 0.75]}
                    for index, _ in enumerate(inputs)
                ],
                "usage": {"total_tokens": len(inputs)},
            },
        )
    return httpx.Response(200, json={"data": []})


def bootstrap_runtime(tmp_path: Path) -> tuple[StorageRuntime, ModelGatewayRuntime, str]:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    runtime = ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(model_transport)),
    )
    with storage.session() as session:
        workspace = WorkspaceService(session).create_workspace(WorkspaceCreate(name="Knowledge"))
    with storage.session() as session:
        models = ModelService(session, runtime)
        provider = models.create_provider(
            ProviderCreate(
                name="Embedding Test",
                provider_type="openai_compatible",
                base_url="http://127.0.0.1:12345",
                requires_credential=False,
            )
        )
        model = models.create_model(
            ModelCreate(
                provider_id=provider.id,
                model_key="embed-test",
                display_name="Embedding Test",
                capabilities=ModelCapabilities(embeddings=True),
            )
        )
        models.update_settings(ModelSettingsUpdate(default_embedding_model_id=model.id))
    return storage, runtime, workspace.id


def make_processor(
    tmp_path: Path,
    storage: StorageRuntime,
    runtime: ModelGatewayRuntime,
    vector_index: FakeVectorIndex,
) -> IngestionProcessor:
    return IngestionProcessor(
        storage=storage,
        files_root=tmp_path / "files",
        model_runtime=runtime,
        vector_index=vector_index,
        config=ProcessorConfig(
            chunk_size_chars=250,
            chunk_overlap_chars=30,
            embedding_batch_size=2,
            max_upload_bytes=1024 * 1024,
        ),
    )


def test_worker_ingests_chunks_and_vectors_then_deletes(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage, runtime, workspace_id = bootstrap_runtime(tmp_path)
        vector_index = FakeVectorIndex()
        processor = make_processor(tmp_path, storage, runtime, vector_index)
        try:
            with storage.session() as session:
                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                document, job = service.upload_document(
                    workspace_id=workspace_id,
                    filename="notes.txt",
                    media_type="text/plain",
                    content=("Nexus Brain knowledge. " * 80).encode(),
                )

            assert await processor.run_once(worker_id="test-worker") is True
            with storage.session() as session:
                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                ready = service.get_document(document.id)
                chunks = service.list_chunks(document.id)
                completed = next(
                    item for item in service.list_jobs(workspace_id) if item.id == job.id
                )
                assert ready.status == "ready"
                assert ready.chunk_count == len(chunks) > 1
                assert ready.embedding_dimensions == 3
                assert completed.status == "succeeded"
                metadata = json.loads(chunks[0].metadata_json or "{}")
                assert metadata["source"] == "s4.5-phase2"
                assert metadata["document_ir_schema"] == "nexus-document-ir/v1"
                assert metadata["chunk_plan_schema"] == "nexus-chunk-plan/v1"
                assert metadata["chunk_strategy"] == "structure-aware-v2"
                assert metadata["parser_id"] == "plain-text-v1"
                assert metadata["element_counts"] == {"paragraph": 1}
                assert metadata["element_ids"] == ["e000000"]
                assert metadata["parent_key"] == "root"
                assert metadata["quality_heuristic_score"] >= 0
                ir_path = (
                    tmp_path / "files" / workspace_id / document.id / "derived" / "document-ir.json"
                )
                ir_payload = json.loads(ir_path.read_text(encoding="utf-8"))
                assert ir_payload["schema_version"] == "nexus-document-ir/v1"
                assert ir_payload["parser_id"] == "plain-text-v1"
                assert ir_payload["elements"][0]["kind"] == "paragraph"
                chunk_plan_path = (
                    tmp_path / "files" / workspace_id / document.id / "derived" / "chunk-plan.json"
                )
                chunk_plan_payload = json.loads(chunk_plan_path.read_text(encoding="utf-8"))
                assert chunk_plan_payload["schema_version"] == "nexus-chunk-plan/v1"
                assert chunk_plan_payload["strategy_id"] == "structure-aware-v2"
                assert chunk_plan_payload["quality"]["source_element_coverage"] == 1.0
                assert len(chunk_plan_payload["chunks"]) == len(chunks)
                quality_path = (
                    tmp_path
                    / "files"
                    / workspace_id
                    / document.id
                    / "derived"
                    / "quality-report.json"
                )
                quality_payload = json.loads(quality_path.read_text(encoding="utf-8"))
                assert quality_payload["schema_version"] == "nexus-ingestion-quality/v2"
                assert quality_payload["parsing"]["parser_id"] == "plain-text-v1"
                assert quality_payload["chunking"]["source_element_coverage"] == 1.0
                inspector = service.inspect_document(document.id)
                assert inspector.overview.parser_id == "plain-text-v1"
                assert inspector.overview.chunk_strategy == "structure-aware-v2"
                assert inspector.quality.chunking.chunk_count == len(chunks)
                attempt_count = (
                    session.query(IngestionJobAttemptModel).filter_by(job_id=job.id).count()
                )
                assert attempt_count == 1
                assert ready.qdrant_collection is not None
                collection = ready.qdrant_collection
                assert len(vector_index.points[collection]) == len(chunks)

                delete_job = service.request_delete(document.id)

            assert await processor.run_once(worker_id="test-worker") is True
            with storage.session() as session:
                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                archived = service.get_document(document.id)
                delete_completed = next(
                    item for item in service.list_jobs(workspace_id) if item.id == delete_job.id
                )
                assert archived.status == "archived"
                assert archived.archived_at is not None
                assert service.list_chunks(document.id) == []
                assert delete_completed.status == "succeeded"
            assert vector_index.deleted_documents == [(collection, document.id)]
            assert not list((tmp_path / "files" / workspace_id / document.id).glob("source.*"))
            assert not ir_path.exists()
            assert not chunk_plan_path.exists()
            assert not quality_path.exists()
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_worker_recovers_interrupted_job(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage, runtime, workspace_id = bootstrap_runtime(tmp_path)
        vector_index = FakeVectorIndex()
        processor = make_processor(tmp_path, storage, runtime, vector_index)
        try:
            with storage.session() as session:
                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                _, uploaded_job = service.upload_document(
                    workspace_id=workspace_id,
                    filename="resume.txt",
                    media_type="text/plain",
                    content=b"resume this durable ingestion job",
                )

            with storage.session() as session:
                claimed = session.get(IngestionJobModel, uploaded_job.id)
                assert claimed is not None
                claimed.status = "running"
                claimed.stage = "embedding"
                claimed.attempts = 1
                claimed.lock_owner = "dead-worker"
                claimed.locked_at = utc_now()
                session.commit()

            assert processor.recover_interrupted_jobs() == 1
            with storage.session() as session:
                recovered = session.get(IngestionJobModel, uploaded_job.id)
                assert recovered is not None
                assert recovered.status == "pending"
                assert recovered.stage == "queued"
                assert recovered.lock_owner is None
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

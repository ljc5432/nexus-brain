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
        self.points: dict[str, dict[str, VectorPoint]] = {}

    async def ready(self) -> bool:
        return True

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        del name, dimensions

    async def upsert(self, name: str, points: list[VectorPoint]) -> None:
        collection = self.points.setdefault(name, {})
        for point in points:
            collection[point.id] = point

    async def delete_document(self, name: str, document_id: str) -> None:
        collection = self.points.setdefault(name, {})
        for point_id, point in list(collection.items()):
            if point.payload.get("document_id") == document_id:
                del collection[point_id]


def make_runtime(
    tmp_path: Path,
    *,
    provider_state: dict[str, str],
) -> tuple[StorageRuntime, ModelGatewayRuntime, str]:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/embeddings":
            return httpx.Response(200, json={"data": []})
        if provider_state["mode"] == "payment":
            return httpx.Response(
                402,
                json={"code": 30001, "message": "balance is insufficient", "data": None},
            )
        if provider_state["mode"] == "unavailable":
            return httpx.Response(503, json={"error": {"message": "temporarily unavailable"}})
        payload = json.loads(request.content)
        inputs = payload["input"]
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": index, "embedding": [0.1, 0.2, 0.3]} for index, _ in enumerate(inputs)
                ],
                "usage": {"total_tokens": len(inputs)},
            },
        )

    runtime = ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    with storage.session() as session:
        workspace = WorkspaceService(session).create_workspace(WorkspaceCreate(name="Retry"))
    with storage.session() as session:
        models = ModelService(session, runtime)
        provider = models.create_provider(
            ProviderCreate(
                name="Embedding",
                provider_type="openai_compatible",
                base_url="https://models.example/v1",
                requires_credential=False,
                max_retries=2,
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
) -> IngestionProcessor:
    return IngestionProcessor(
        storage=storage,
        files_root=tmp_path / "files",
        model_runtime=runtime,
        vector_index=FakeVectorIndex(),
        config=ProcessorConfig(
            chunk_size_chars=250,
            chunk_overlap_chars=30,
            embedding_batch_size=2,
            max_upload_bytes=1024 * 1024,
        ),
    )


def test_payment_failure_waits_for_manual_retry_and_starts_a_new_retry_cycle(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        provider_state = {"mode": "payment"}
        storage, runtime, workspace_id = make_runtime(tmp_path, provider_state=provider_state)
        processor = make_processor(tmp_path, storage, runtime)
        try:
            with storage.session() as session:
                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                document, job = service.upload_document(
                    workspace_id=workspace_id,
                    filename="payment.txt",
                    media_type="text/plain",
                    content=b"Nexus-Brain payment retry semantics.",
                )

            assert await processor.run_once(worker_id="test-worker") is True
            with storage.session() as session:
                failed = session.get(IngestionJobModel, job.id)
                assert failed is not None
                assert failed.status == "failed"
                assert failed.error_code == "MODEL_PAYMENT_REQUIRED"
                assert failed.attempts == 1
                attempts = (
                    session.query(IngestionJobAttemptModel)
                    .filter_by(job_id=job.id)
                    .order_by(IngestionJobAttemptModel.attempt_no)
                    .all()
                )
                assert [item.attempt_no for item in attempts] == [1]

                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                retried = service.retry_job(job.id)
                assert retried.status == "pending"
                assert retried.attempts == 0

            provider_state["mode"] = "ok"
            assert await processor.run_once(worker_id="test-worker") is True

            with storage.session() as session:
                succeeded = session.get(IngestionJobModel, job.id)
                assert succeeded is not None
                assert succeeded.status == "succeeded"
                assert succeeded.attempts == 1
                attempts = (
                    session.query(IngestionJobAttemptModel)
                    .filter_by(job_id=job.id)
                    .order_by(IngestionJobAttemptModel.attempt_no)
                    .all()
                )
                assert [item.attempt_no for item in attempts] == [1, 2]

                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                ready = service.get_document(document.id)
                assert ready.status == "ready"
                assert ready.chunk_count > 0
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_interrupted_attempt_is_requeued_without_consuming_retry_budget(tmp_path: Path) -> None:
    async def scenario() -> None:
        provider_state = {"mode": "ok"}
        storage, runtime, workspace_id = make_runtime(tmp_path, provider_state=provider_state)
        processor = make_processor(tmp_path, storage, runtime)
        try:
            with storage.session() as session:
                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                _, job = service.upload_document(
                    workspace_id=workspace_id,
                    filename="restart.txt",
                    media_type="text/plain",
                    content=b"restart recovery must preserve the retry budget",
                )
                stored = session.get(IngestionJobModel, job.id)
                assert stored is not None
                stored.status = "running"
                stored.stage = "embedding"
                stored.attempts = 1
                stored.lock_owner = "dead-worker"
                stored.locked_at = utc_now()
                session.add(
                    IngestionJobAttemptModel(
                        id="attempt-interrupted",
                        job_id=job.id,
                        attempt_no=1,
                        stage="embedding",
                        started_at=utc_now(),
                        finished_at=None,
                        error_code=None,
                        error_summary=None,
                    )
                )
                session.commit()

            assert processor.recover_interrupted_jobs() == 1
            with storage.session() as session:
                recovered = session.get(IngestionJobModel, job.id)
                assert recovered is not None
                assert recovered.status == "pending"
                assert recovered.attempts == 0

            assert await processor.run_once(worker_id="replacement-worker") is True
            with storage.session() as session:
                completed = session.get(IngestionJobModel, job.id)
                assert completed is not None
                assert completed.status == "succeeded"
                assert completed.attempts == 1
                attempts = (
                    session.query(IngestionJobAttemptModel)
                    .filter_by(job_id=job.id)
                    .order_by(IngestionJobAttemptModel.attempt_no)
                    .all()
                )
                assert [item.attempt_no for item in attempts] == [1, 2]
                assert attempts[0].error_code == "JOB_INTERRUPTED"
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_retryable_provider_failure_stops_at_the_automatic_retry_budget(tmp_path: Path) -> None:
    async def scenario() -> None:
        provider_state = {"mode": "unavailable"}
        storage, runtime, workspace_id = make_runtime(tmp_path, provider_state=provider_state)
        processor = make_processor(tmp_path, storage, runtime)
        try:
            with storage.session() as session:
                service = KnowledgeService(
                    session,
                    files_root=tmp_path / "files",
                    max_upload_bytes=1024 * 1024,
                )
                _, job = service.upload_document(
                    workspace_id=workspace_id,
                    filename="automatic-retry.txt",
                    media_type="text/plain",
                    content=b"retry a temporary provider outage",
                )

            for expected_attempt in (1, 2, 3):
                assert await processor.run_once(worker_id="test-worker") is True
                with storage.session() as session:
                    stored = session.get(IngestionJobModel, job.id)
                    assert stored is not None
                    assert stored.attempts == expected_attempt
                    if expected_attempt < stored.max_attempts:
                        assert stored.status == "pending"
                        # Skip backoff in this deterministic test.
                        stored.available_at = utc_now()
                        session.commit()
                    else:
                        assert stored.status == "failed"
                        assert stored.error_code == "MODEL_UNAVAILABLE"

            with storage.session() as session:
                attempts = (
                    session.query(IngestionJobAttemptModel)
                    .filter_by(job_id=job.id)
                    .order_by(IngestionJobAttemptModel.attempt_no)
                    .all()
                )
                assert [item.attempt_no for item in attempts] == [1, 2, 3]
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

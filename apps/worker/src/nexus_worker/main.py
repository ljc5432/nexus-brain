from __future__ import annotations

import asyncio
import platform
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import Depends, FastAPI, Request, Response, status
from nexus_agent_runtime.action_graph import ActionProcessor
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_core.concurrency import FileSlots
from nexus_core.config import Settings, get_settings
from nexus_core.errors import install_exception_handlers
from nexus_core.http_middleware import RequestContextMiddleware
from nexus_core.knowledge.processor import IngestionProcessor, ProcessorConfig
from nexus_core.knowledge.vector_index import QdrantVectorIndex
from nexus_core.logging import configure_logging
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.release_identity import PRODUCT_VERSION, release_identity_payload
from nexus_core.runtime_auth import require_runtime_token, runtime_token_header
from nexus_core.storage import StorageRuntime

ShutdownCallback = Callable[[], None]


def create_worker_app(
    settings: Settings | None = None,
    *,
    shutdown_callback: ShutdownCallback | None = None,
) -> FastAPI:
    """Create the durable S4 ingestion worker.

    When ``qdrant_url`` is absent (for example isolated lifecycle unit tests), the worker still
    exposes its S1 health shell but does not start the ingestion loop. Desktop runtime always
    injects
    the loopback Qdrant URL before launching the worker.
    """

    resolved = settings or get_settings()
    paths = resolved.app_paths()
    paths.ensure()
    configure_logging(resolved.log_level, service="worker", logs_dir=paths.logs_dir)

    @asynccontextmanager
    async def owned_lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.ready = False
        app.state.heartbeat = asyncio.get_running_loop().time()
        app.state.ingestion_enabled = resolved.qdrant_url is not None
        app.state.research_enabled = resolved.qdrant_url is not None
        app.state.action_enabled = resolved.qdrant_url is not None

        async def heartbeat() -> None:
            while True:
                app.state.heartbeat = asyncio.get_running_loop().time()
                await asyncio.sleep(1.0)

        heartbeat_task = asyncio.create_task(heartbeat(), name="worker-heartbeat")
        ingestion_tasks: list[asyncio.Task[None]] = []
        research_task: asyncio.Task[None] | None = None
        action_task: asyncio.Task[None] | None = None
        research_processor: ResearchProcessor | None = None
        action_processor: ActionProcessor | None = None
        storage: StorageRuntime | None = None
        model_runtime: ModelGatewayRuntime | None = None
        vector_index: QdrantVectorIndex | None = None

        if resolved.qdrant_url is not None:
            storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
            storage.initialize()
            model_runtime = ModelGatewayRuntime(
                concurrency_dir=paths.runtime_dir / "concurrency",
                max_concurrency=resolved.model_max_concurrency,
                max_waiters=resolved.model_max_waiters,
                queue_timeout=resolved.model_queue_timeout_seconds,
            )
            vector_index = QdrantVectorIndex(resolved.qdrant_url)
            if not await vector_index.ready():
                raise RuntimeError("Qdrant is not ready for the ingestion worker")

            processor = IngestionProcessor(
                storage=storage,
                files_root=paths.files_dir,
                model_runtime=model_runtime,
                vector_index=vector_index,
                config=ProcessorConfig(
                    chunk_size_chars=resolved.chunk_size_chars,
                    chunk_overlap_chars=resolved.chunk_overlap_chars,
                    embedding_batch_size=resolved.embedding_batch_size,
                    max_upload_bytes=resolved.max_upload_bytes,
                ),
            )
            processor.recover_interrupted_jobs()
            worker_id = f"worker-{uuid4()}"

            async def consume_jobs() -> None:
                while True:
                    processed = await processor.run_once(worker_id=worker_id)
                    if not processed:
                        await asyncio.sleep(resolved.ingestion_poll_interval_seconds)

            ingestion_tasks = [
                asyncio.create_task(consume_jobs(), name=f"ingestion-consumer-{slot}")
                for slot in range(resolved.ingestion_concurrency)
            ]

            research_processor = ResearchProcessor(
                storage=storage,
                model_runtime=model_runtime,
                vector_index=vector_index,
                checkpoint_path=paths.runtime_dir / "research-checkpoints.sqlite3",
            )
            await research_processor.start()
            research_processor.recover_interrupted_runs()

            async def consume_research() -> None:
                while True:
                    processed = await research_processor.run_once(worker_id=worker_id)
                    if not processed:
                        await asyncio.sleep(resolved.research_poll_interval_seconds)

            research_task = asyncio.create_task(consume_research(), name="research-consumer")

            action_processor = ActionProcessor(
                storage=storage,
                model_runtime=model_runtime,
                vector_index=vector_index,
                app_paths=paths,
                checkpoint_path=paths.runtime_dir / "action-checkpoints.sqlite3",
            )
            await action_processor.start()
            action_processor.recover_interrupted_runs()

            async def consume_actions() -> None:
                while True:
                    processed = await action_processor.run_once(worker_id=worker_id)
                    if not processed:
                        await asyncio.sleep(resolved.action_poll_interval_seconds)

            action_task = asyncio.create_task(consume_actions(), name="action-consumer")

        app.state.consumer_tasks = [
            *ingestion_tasks,
            *([research_task] if research_task else []),
            *([action_task] if action_task else []),
        ]
        app.state.ready = True
        try:
            yield
        finally:
            app.state.ready = False
            if action_task is not None:
                action_task.cancel()
                await asyncio.gather(action_task, return_exceptions=True)
            if research_task is not None:
                research_task.cancel()
                await asyncio.gather(research_task, return_exceptions=True)
            for task in ingestion_tasks:
                task.cancel()
            await asyncio.gather(*ingestion_tasks, return_exceptions=True)
            if action_processor is not None:
                await action_processor.close()
            if research_processor is not None:
                await research_processor.close()
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
            if vector_index is not None:
                await vector_index.close()
            if model_runtime is not None:
                await model_runtime.close()
            if storage is not None:
                storage.close()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Recovery is safe only after exclusive ownership of this data directory.
        with FileSlots(paths.runtime_dir / "concurrency").hold("worker-process"):
            async with owned_lifespan(app):
                yield

    app = FastAPI(
        title="Nexus-Brain Worker",
        version=PRODUCT_VERSION,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(RequestContextMiddleware)
    install_exception_handlers(app)

    @app.get("/health/live", tags=["runtime"])
    async def health_live() -> dict[str, str]:
        return {"status": "alive", "service": "worker"}

    @app.get("/health/ready", tags=["runtime"])
    async def health_ready(request: Request, response: Response) -> dict[str, str | bool]:
        ready = bool(getattr(request.app.state, "ready", False)) and all(
            not task.done() for task in getattr(request.app.state, "consumer_tasks", [])
        )
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "ready" if ready else "starting",
            "service": "worker",
            "ready": ready,
            "ingestion_enabled": bool(getattr(request.app.state, "ingestion_enabled", False)),
            "research_enabled": bool(getattr(request.app.state, "research_enabled", False)),
            "action_enabled": bool(getattr(request.app.state, "action_enabled", False)),
        }

    @app.get("/version", tags=["runtime"])
    async def version() -> dict[str, str]:
        payload = release_identity_payload()
        payload.update(
            {
                "service": "worker",
                "python": platform.python_version(),
            }
        )
        return payload

    @app.post("/runtime/shutdown", tags=["runtime"], include_in_schema=False)
    async def runtime_shutdown(
        supplied_token: str | None = Depends(runtime_token_header),
    ) -> dict[str, str]:
        require_runtime_token(resolved, supplied_token)
        if shutdown_callback is not None:
            shutdown_callback()
        return {"status": "shutting_down"}

    return app


app = create_worker_app()

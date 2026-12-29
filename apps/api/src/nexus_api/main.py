from __future__ import annotations

import asyncio
import platform
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Request, Response, status
from nexus_core.action import ToolRegistry, build_builtin_tool_registry
from nexus_core.concurrency import FileSlots, run_sync_joined
from nexus_core.config import Settings, get_settings
from nexus_core.errors import install_exception_handlers
from nexus_core.http_middleware import RequestContextMiddleware
from nexus_core.knowledge.vector_index import QdrantVectorIndex
from nexus_core.logging import configure_logging
from nexus_core.model_gateway import CredentialStore, ModelGatewayRuntime
from nexus_core.observability import record_event
from nexus_core.observability.retention import (
    DEFAULT_CLEANUP_INTERVAL_SECONDS,
    DEFAULT_DIAGNOSTICS_MAX_EXPORTS,
    DEFAULT_DIAGNOSTICS_RETENTION_DAYS,
    DEFAULT_LOG_RETENTION_DAYS,
    cleanup_observability_storage,
)
from nexus_core.release_identity import PRODUCT_VERSION, release_identity_payload
from nexus_core.runtime_auth import require_runtime_token, runtime_token_header
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ConversationMessageModel, utc_now
from sqlalchemy import update

from nexus_api.concurrency import AdmissionMiddleware
from nexus_api.dependencies import require_product_runtime_token
from nexus_api.routes.action import router as action_router
from nexus_api.routes.assistant import router as assistant_router
from nexus_api.routes.diagnostics import router as diagnostics_router
from nexus_api.routes.evaluation import router as evaluation_router
from nexus_api.routes.knowledge import router as knowledge_router
from nexus_api.routes.memory import router as memory_router
from nexus_api.routes.model_gateway import router as model_gateway_router
from nexus_api.routes.models import router as models_router
from nexus_api.routes.research import router as research_router
from nexus_api.routes.retrieval import router as retrieval_router
from nexus_api.routes.storage import router as storage_router
from nexus_api.routes.workspaces import router as workspace_router

ShutdownCallback = Callable[[], None]


def create_app(
    settings: Settings | None = None,
    *,
    shutdown_callback: ShutdownCallback | None = None,
    credential_store: CredentialStore | None = None,
    model_http_client: httpx.AsyncClient | None = None,
    action_registry: ToolRegistry | None = None,
) -> FastAPI:
    """Create the FastAPI sidecar with S10 Evaluation and the closed S0-S9 foundations.

    SQLite remains the business source of truth, Qdrant remains a rebuildable retrieval index, and
    provider credentials stay in the operating-system credential store. Injected test hooks keep
    model and retrieval tests deterministic without touching real credentials or the public
    internet.
    """

    resolved = settings or get_settings()
    paths = resolved.app_paths()
    paths.ensure()
    configure_logging(resolved.log_level, service="api", logs_dir=paths.logs_dir)

    @asynccontextmanager
    async def owned_lifespan(app: FastAPI) -> AsyncIterator[None]:
        probe = paths.runtime_dir / "api-readiness.probe"
        probe.write_text("ready", encoding="utf-8")
        probe.unlink(missing_ok=True)

        storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
        storage.initialize()
        model_runtime = ModelGatewayRuntime(
            credential_store=credential_store,
            http_client=model_http_client,
            concurrency_dir=paths.runtime_dir / "concurrency",
            max_concurrency=resolved.model_max_concurrency,
            max_waiters=resolved.model_max_waiters,
            queue_timeout=resolved.model_queue_timeout_seconds,
        )
        with storage.session() as session:
            session.execute(
                update(ConversationMessageModel)
                .where(ConversationMessageModel.status == "pending")
                .values(status="failed", error_code="ASSISTANT_INTERRUPTED", updated_at=utc_now())
            )
            session.commit()
        vector_index = QdrantVectorIndex(resolved.qdrant_url) if resolved.qdrant_url else None

        def cleanup_observability_files() -> None:
            try:
                report = cleanup_observability_storage(
                    logs_dir=paths.logs_dir,
                    diagnostics_dir=paths.diagnostics_dir,
                    log_retention_days=DEFAULT_LOG_RETENTION_DAYS,
                    diagnostics_retention_days=DEFAULT_DIAGNOSTICS_RETENTION_DAYS,
                    diagnostics_max_exports=DEFAULT_DIAGNOSTICS_MAX_EXPORTS,
                )
            except OSError:
                record_event(
                    "observability.cleanup.failed",
                    component="observability",
                    status="failed",
                    error_code="OBSERVABILITY_CLEANUP_FAILED",
                    retryable=True,
                )
                return
            record_event(
                "observability.cleanup.completed",
                component="observability",
                attributes={
                    "removed_log_files": report.removed_log_files,
                    "removed_diagnostic_exports": report.removed_diagnostic_exports,
                    "reclaimed_bytes": report.reclaimed_bytes,
                    "log_retention_days": DEFAULT_LOG_RETENTION_DAYS,
                    "diagnostics_retention_days": DEFAULT_DIAGNOSTICS_RETENTION_DAYS,
                    "diagnostics_max_exports": DEFAULT_DIAGNOSTICS_MAX_EXPORTS,
                },
            )

        cleanup_observability_files()

        async def retention_loop() -> None:
            while True:
                await asyncio.sleep(DEFAULT_CLEANUP_INTERVAL_SECONDS)
                await run_sync_joined(cleanup_observability_files)

        retention_task = asyncio.create_task(
            retention_loop(),
            name="observability-retention",
        )

        app.state.storage = storage
        app.state.action_registry = action_registry or build_builtin_tool_registry()
        app.state.model_runtime = model_runtime
        app.state.vector_index = vector_index
        app.state.ready = True
        try:
            yield
        finally:
            app.state.ready = False
            retention_task.cancel()
            await asyncio.gather(retention_task, return_exceptions=True)
            if vector_index is not None:
                await vector_index.close()
            await model_runtime.close()
            storage.close()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with FileSlots(paths.runtime_dir / "concurrency").hold("api-process"):
            async with owned_lifespan(app):
                yield

    app = FastAPI(
        title="Nexus-Brain API",
        version=PRODUCT_VERSION,
        docs_url="/docs" if resolved.profile != "prod" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.add_middleware(AdmissionMiddleware, settings=resolved)
    app.add_middleware(RequestContextMiddleware)
    install_exception_handlers(app)

    # Product endpoints are protected when the API is launched by Tauri. Health/version endpoints
    # remain public loopback probes so RuntimeSupervisor can determine lifecycle state.
    product_dependencies = [Depends(require_product_runtime_token)]
    app.include_router(storage_router, dependencies=product_dependencies)
    app.include_router(workspace_router, dependencies=product_dependencies)
    app.include_router(models_router, dependencies=product_dependencies)
    app.include_router(model_gateway_router, dependencies=product_dependencies)
    app.include_router(knowledge_router, dependencies=product_dependencies)
    app.include_router(retrieval_router, dependencies=product_dependencies)
    app.include_router(assistant_router, dependencies=product_dependencies)
    app.include_router(memory_router, dependencies=product_dependencies)
    app.include_router(research_router, dependencies=product_dependencies)
    app.include_router(action_router, dependencies=product_dependencies)
    app.include_router(evaluation_router, dependencies=product_dependencies)
    app.include_router(diagnostics_router, dependencies=product_dependencies)

    @app.get("/health/live", tags=["runtime"])
    async def health_live() -> dict[str, str]:
        return {"status": "alive", "service": "api"}

    @app.get("/health/ready", tags=["runtime"])
    async def health_ready(request: Request, response: Response) -> dict[str, str | bool]:
        storage = getattr(request.app.state, "storage", None)
        model_runtime = getattr(request.app.state, "model_runtime", None)
        database_ready = isinstance(storage, StorageRuntime) and storage.ping()
        gateway_ready = isinstance(model_runtime, ModelGatewayRuntime)
        ready = (
            bool(getattr(request.app.state, "ready", False)) and database_ready and gateway_ready
        )
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "ready" if ready else "starting",
            "service": "api",
            "ready": ready,
            "database_ready": database_ready,
            "model_gateway_ready": gateway_ready,
        }

    @app.get("/version", tags=["runtime"])
    async def version() -> dict[str, str]:
        payload = release_identity_payload()
        payload.update(
            {
                "service": "api",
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

    @app.get("/foundation", tags=["foundation"])
    async def foundation() -> dict[str, str]:
        return {"status": "ok", "profile": resolved.profile, "stage": "S10"}

    return app


app = create_app()

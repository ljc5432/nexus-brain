from __future__ import annotations

import platform
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response, status
from nexus_core.config import Settings, get_settings
from nexus_core.errors import install_exception_handlers
from nexus_core.http_middleware import RequestContextMiddleware
from nexus_core.logging import configure_logging
from nexus_core.runtime_auth import require_runtime_token, runtime_token_header
from nexus_core.storage import StorageRuntime

from nexus_api.routes.storage import router as storage_router
from nexus_api.routes.workspaces import router as workspace_router

APP_VERSION = "0.2.0"
ShutdownCallback = Callable[[], None]


def create_app(
    settings: Settings | None = None,
    *,
    shutdown_callback: ShutdownCallback | None = None,
) -> FastAPI:
    """Create the FastAPI sidecar with S2 persistent storage readiness.

    S1 considered the API ready after its application-data directory was writable. S2 tightens the
    contract: migrations must succeed and SQLite must answer a live query before readiness is true.
    """

    resolved = settings or get_settings()
    configure_logging(resolved.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        paths = resolved.app_paths()
        paths.ensure()

        probe = paths.runtime_dir / "api-readiness.probe"
        probe.write_text("ready", encoding="utf-8")
        probe.unlink(missing_ok=True)

        storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
        storage.initialize()
        app.state.storage = storage
        app.state.ready = True
        try:
            yield
        finally:
            app.state.ready = False
            storage.close()

    app = FastAPI(
        title="Nexus-Brain API",
        version=APP_VERSION,
        docs_url="/docs" if resolved.profile != "prod" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(RequestContextMiddleware)
    install_exception_handlers(app)
    app.include_router(storage_router)
    app.include_router(workspace_router)

    @app.get("/health/live", tags=["runtime"])
    async def health_live() -> dict[str, str]:
        return {"status": "alive", "service": "api"}

    @app.get("/health/ready", tags=["runtime"])
    async def health_ready(request: Request, response: Response) -> dict[str, str | bool]:
        storage = getattr(request.app.state, "storage", None)
        database_ready = isinstance(storage, StorageRuntime) and storage.ping()
        ready = bool(getattr(request.app.state, "ready", False)) and database_ready
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "ready" if ready else "starting",
            "service": "api",
            "ready": ready,
            "database_ready": database_ready,
        }

    @app.get("/version", tags=["runtime"])
    async def version() -> dict[str, str]:
        return {
            "service": "api",
            "version": APP_VERSION,
            "python": platform.python_version(),
        }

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
        return {"status": "ok", "profile": resolved.profile, "stage": "S2"}

    return app


app = create_app()

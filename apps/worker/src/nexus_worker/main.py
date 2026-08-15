from __future__ import annotations

import asyncio
import platform
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response, status
from nexus_core.config import Settings, get_settings
from nexus_core.errors import install_exception_handlers
from nexus_core.http_middleware import RequestContextMiddleware
from nexus_core.logging import configure_logging
from nexus_core.runtime_auth import require_runtime_token, runtime_token_header

APP_VERSION = "0.1.0"
ShutdownCallback = Callable[[], None]


def create_worker_app(
    settings: Settings | None = None,
    *,
    shutdown_callback: ShutdownCallback | None = None,
) -> FastAPI:
    """Create the S1 worker lifecycle shell.

    The worker is intentionally a separate process now, before durable jobs exist. S2/S4 will
    attach the SQLite-backed durable queue to this process. Keeping lifecycle and persistence
    separate avoids introducing a temporary queue that would immediately be replaced.
    """

    resolved = settings or get_settings()
    configure_logging(resolved.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        paths = resolved.app_paths()
        paths.ensure()
        app.state.ready = True
        app.state.heartbeat = asyncio.get_running_loop().time()

        async def heartbeat() -> None:
            while True:
                app.state.heartbeat = asyncio.get_running_loop().time()
                await asyncio.sleep(1.0)

        heartbeat_task = asyncio.create_task(heartbeat(), name="worker-heartbeat")
        try:
            yield
        finally:
            app.state.ready = False
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)

    app = FastAPI(
        title="Nexus-Brain Worker",
        version=APP_VERSION,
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
        ready = bool(getattr(request.app.state, "ready", False))
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "ready" if ready else "starting",
            "service": "worker",
            "ready": ready,
        }

    @app.get("/version", tags=["runtime"])
    async def version() -> dict[str, str]:
        return {
            "service": "worker",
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

    return app


app = create_worker_app()

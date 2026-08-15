from __future__ import annotations

import uvicorn
from nexus_core.config import get_settings

from nexus_worker.main import create_worker_app


def main() -> None:
    settings = get_settings()
    server_ref: list[uvicorn.Server] = []

    def request_shutdown() -> None:
        if server_ref:
            server_ref[0].should_exit = True

    app = create_worker_app(settings, shutdown_callback=request_shutdown)
    server = uvicorn.Server(
        uvicorn.Config(
            app=app,
            host=settings.worker_host,
            port=settings.worker_port,
            log_config=None,
            access_log=False,
        )
    )
    server_ref.append(server)
    server.run()


if __name__ == "__main__":
    main()

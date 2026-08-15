from __future__ import annotations

import uvicorn
from nexus_core.config import get_settings

from nexus_api.main import create_app


def main() -> None:
    """Run the API as a supervisor-managed sidecar.

    We create ``uvicorn.Server`` ourselves instead of invoking the Uvicorn CLI so the protected
    `/runtime/shutdown` endpoint can request a graceful server exit.
    """

    settings = get_settings()
    server_ref: list[uvicorn.Server] = []

    def request_shutdown() -> None:
        if server_ref:
            server_ref[0].should_exit = True

    app = create_app(settings, shutdown_callback=request_shutdown)
    server = uvicorn.Server(
        uvicorn.Config(
            app=app,
            host=settings.api_host,
            port=settings.api_port,
            log_config=None,
            access_log=False,
        )
    )
    server_ref.append(server)
    server.run()


if __name__ == "__main__":
    main()

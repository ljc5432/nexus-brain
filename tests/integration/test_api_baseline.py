from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings


def test_foundation_endpoint_returns_request_id(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", data_dir=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/foundation")

    assert response.status_code == 200
    assert response.json()["stage"] == "S10"
    assert response.headers["x-request-id"]


def test_unhandled_500_uses_error_envelope(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", data_dir=tmp_path))

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("internal detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/boom", headers={"X-Request-ID": "req-known"})

    assert response.status_code == 500
    assert response.headers["x-request-id"] == "req-known"
    assert response.json() == {
        "error": {
            "code": "INTERNAL_ERROR",
            "message": "An internal error occurred.",
            "request_id": "req-known",
            "run_id": None,
            "details": None,
        }
    }

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings


def test_diagnostics_snapshot_and_export(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", data_dir=tmp_path))
    with TestClient(app) as client:
        foundation = client.get("/foundation")
        assert foundation.status_code == 200
        snapshot = client.get("/api/v1/diagnostics/snapshot")
        assert snapshot.status_code == 200
        payload = snapshot.json()
        assert payload["retention"]["backup_count"] == 5
        assert Path(payload["log_directory"]) == tmp_path / "logs"

        exported = client.post(
            "/api/v1/diagnostics/export",
            json={"runtime_snapshot": {"overall_ready": True}, "runtime_logs": []},
        )
        assert exported.status_code == 200
        export_payload = exported.json()
        assert Path(export_payload["path"]).exists()
        assert Path(export_payload["path"]).parent == tmp_path / "diagnostics"


def test_http_requests_return_trace_id(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", data_dir=tmp_path))
    with TestClient(app) as client:
        response = client.get("/foundation", headers={"X-Request-ID": "request-42"})

    assert response.headers["x-request-id"] == "request-42"
    assert response.headers["x-nexus-trace-id"] == "request-42"


def test_diagnostics_snapshot_can_focus_older_research_run(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True)
    run_id = "research-run-api-focus"
    (logs_dir / "worker.jsonl").write_text(
        "\n".join(
            [
                '{"timestamp":"2026-08-28T09:00:00+00:00","level":"INFO","service":"worker","event":"research.ledger.completed","component":"research","operation_id":"research-run-api-focus","status":"ok"}',
                *[
                    f'{{"timestamp":"2026-08-28T10:00:{index:02d}+00:00","level":"INFO","service":"api","event":"http.request.completed","component":"http","trace_id":"http-{index}","duration_ms":10,"status":"ok","metric":"http.request"}}'
                    for index in range(50)
                ],
            ]
        ),
        encoding="utf-8",
    )
    app = create_app(Settings(profile="test", data_dir=tmp_path))

    with TestClient(app) as client:
        response = client.get(
            "/api/v1/diagnostics/snapshot",
            params={"event_limit": 50, "correlation_id": run_id},
        )

    assert response.status_code == 200
    payload = response.json()
    assert [trace["trace_id"] for trace in payload["recent_traces"]] == [run_id]
    assert payload["recent_operations"][0]["event"] == "research.ledger.completed"

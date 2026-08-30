from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings


def test_diagnostics_snapshot_focuses_action_run(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True)
    run_id = "action-run-focus"
    (logs_dir / "worker.jsonl").write_text(
        "\n".join(
            [
                '{"timestamp":"2026-08-30T04:00:00+00:00","level":"INFO",'
                '"service":"worker","event":"action.policy.approval_required",'
                '"component":"action","operation_id":"action-run-focus",'
                '"status":"ok","attributes":{"tool_name":"artifact.create"}}',
                '{"timestamp":"2026-08-30T04:00:01+00:00","level":"INFO",'
                '"service":"worker","event":"action.waiting_approval",'
                '"component":"action","operation_id":"action-run-focus",'
                '"status":"ok","duration_ms":20}',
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
    assert {event["event"] for event in payload["recent_operations"]} >= {
        "action.policy.approval_required",
        "action.waiting_approval",
    }

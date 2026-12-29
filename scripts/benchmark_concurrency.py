"""Isolated loopback-HTTP benchmark; no keyring, real providers or user data.

Run with the repository Python environment. The provider has a declared four-call
capacity and 200 ms service time; the index is in memory. These are application
backpressure measurements, not external LLM or Qdrant throughput claims.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import socket
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for source in (
    "apps/api/src",
    "apps/worker/src",
    "packages/core/src",
    "packages/agent_runtime/src",
):
    sys.path.insert(0, str(ROOT / source))

import httpx  # noqa: E402
import uvicorn  # noqa: E402


class Provider:
    def __init__(self) -> None:
        self.active = 0
        self.peak = 0
        self.rejected = 0
        self.calls = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.active += 1
        self.calls += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.active > 4:
                self.rejected += 1
                return httpx.Response(429)
            await asyncio.sleep(0.2)
            body = json.loads(request.content)
            if request.url.path.endswith("/embeddings"):
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"index": i, "embedding": [0.1, 0.2, 0.3]}
                            for i, _ in enumerate(body["input"])
                        ]
                    },
                )
            if body.get("stream"):
                return httpx.Response(
                    200,
                    text=(
                        'data: {"choices":[{"delta":{"content":"Synthetic answer."}}]}\n\n'
                        "data: [DONE]\n\n"
                    ),
                )
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "Synthetic answer."}}]}
            )
        finally:
            self.active -= 1


class Index:
    def __init__(self) -> None:
        self.points: dict[str, object] = {}

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        pass

    async def upsert(self, name: str, points: list) -> None:
        self.points.update({point.id: point for point in points})

    async def delete_document(self, name: str, document_id: str) -> None:
        pass


def percentiles(values: list[float]) -> dict[str, float | int]:
    ordered = sorted(values)
    return (
        {
            "count": len(values),
            **{
                key: round(ordered[min(len(ordered) - 1, int(len(ordered) * fraction))] * 1000, 2)
                for key, fraction in (("p50_ms", 0.5), ("p95_ms", 0.95), ("max_ms", 1.0))
            },
        }
        if ordered
        else {"count": 0}
    )


async def run(data_dir: Path) -> dict:
    os.environ["NEXUS_PROFILE"] = "test"
    os.environ["NEXUS_DATA_DIR"] = str(data_dir)
    from nexus_api.main import create_app
    from nexus_core.config import Settings
    from nexus_core.knowledge.processor import IngestionProcessor, ProcessorConfig
    from nexus_core.model_gateway import ModelGatewayRuntime
    from nexus_core.model_gateway.credentials import MemoryCredentialStore

    settings = Settings(profile="test", data_dir=data_dir, ingestion_max_backlog=16)
    provider = Provider()
    app = create_app(
        settings,
        credential_store=MemoryCredentialStore(),
        model_http_client=httpx.AsyncClient(transport=httpx.MockTransport(provider.handle)),
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if serving.done():
            await serving
        await asyncio.sleep(0.01)
    latencies: list[float] = []
    phase_latencies: dict[str, list[float]] = {}
    phase = "model_wave"
    lags: list[float] = []
    stop = asyncio.Event()

    async def probe(client: httpx.AsyncClient) -> None:
        while not stop.is_set():
            started = time.perf_counter()
            response = await client.get("/health/live")
            response.raise_for_status()
            latencies.append(time.perf_counter() - started)
            phase_latencies.setdefault(phase, []).append(latencies[-1])
            deadline = asyncio.get_running_loop().time() + 0.01
            await asyncio.sleep(0.01)
            lags.append(max(0.0, asyncio.get_running_loop().time() - deadline))

    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}",
        trust_env=False,
        timeout=20,
        limits=httpx.Limits(max_connections=64),
    ) as client:

        async def post(path: str, **kwargs) -> dict:
            response = await client.post(path, **kwargs)
            response.raise_for_status()
            return response.json()

        workspace = (await post("/api/v1/workspaces", json={"name": "Synthetic concurrency"}))["id"]
        provider_id = (
            await post(
                "/api/v1/model-providers",
                json={
                    "name": "Synthetic provider",
                    "provider_type": "openai_compatible",
                    "base_url": "http://127.0.0.1:1",
                    "requires_credential": False,
                    "max_retries": 0,
                },
            )
        )["id"]
        model = (
            await post(
                "/api/v1/models",
                json={
                    "provider_id": provider_id,
                    "model_key": "synthetic",
                    "capabilities": {
                        "text_generation": True,
                        "streaming": True,
                        "embeddings": True,
                    },
                },
            )
        )["id"]
        (
            await client.put(
                "/api/v1/model-settings",
                json={
                    "default_generation_model_id": model,
                    "default_embedding_model_id": model,
                },
            )
        ).raise_for_status()
        # Exclude first-use transport/module initialization from steady-state latency.
        (
            await client.post(
                "/api/v1/model-gateway/generate",
                json={
                    "model_id": model,
                    "input": "Warmup synthetic only",
                },
            )
        ).raise_for_status()
        provider.peak = provider.rejected = provider.calls = 0
        probing = asyncio.create_task(probe(client))

        async def generate() -> tuple[int, str, float]:
            started = time.perf_counter()
            response = await client.post(
                "/api/v1/model-gateway/generate",
                json={"model_id": model, "input": "Synthetic load"},
            )
            return (
                response.status_code,
                response.json().get("error", {}).get("code", "ok"),
                time.perf_counter() - started,
            )

        started = time.perf_counter()
        wave = await asyncio.gather(*(generate() for _ in range(32)))
        model_result = {
            "requests": 32,
            "statuses": dict(Counter(str(row[0]) for row in wave)),
            "codes": dict(Counter(row[1] for row in wave)),
            "provider_peak": provider.peak,
            "provider_429": provider.rejected,
            "duration_s": round(time.perf_counter() - started, 3),
            "completed_latency": percentiles([row[2] for row in wave if row[0] == 200]),
        }
        phase = "same_conversation"
        conv = (await post("/api/v1/conversations", json={"workspace_id": workspace}))["id"]

        async def assistant(conversation_id: str) -> tuple[int, list[str]]:
            response = await client.post(
                f"/api/v1/conversations/{conversation_id}/messages/stream",
                json={
                    "query": "quasarzzzz hypothetical",
                    "mode": "knowledge_plus_model",
                },
            )
            return response.status_code, (
                [json.loads(line)["type"] for line in response.text.splitlines()]
                if response.status_code == 200
                else []
            )

        turns = await asyncio.gather(*(assistant(conv) for _ in range(8)))
        thread = (await client.get(f"/api/v1/conversations/{conv}")).json()
        same_conversation = {
            "requests": 8,
            "statuses": dict(Counter(str(row[0]) for row in turns)),
            "completed": sum("completed" in row[1] for row in turns),
            "persisted_messages": len(thread["messages"]),
        }

        phase = "upload_backlog"
        # Fill the queue without a consumer, then test explicit overload.
        upload_times: dict[str, float] = {}
        statuses: Counter = Counter()
        for i in range(20):
            started = time.perf_counter()
            response = await client.post(
                "/api/v1/documents/upload",
                data={"workspace_id": workspace},
                files={
                    "file": (
                        f"synthetic-{i:03}.md",
                        (
                            f"# Synthetic document {i}\n\n"
                            + "Aurora synthetic system uses bounded queues.\n" * 16
                        ).encode(),
                        "text/markdown",
                    )
                },
            )
            statuses[str(response.status_code)] += 1
            if response.status_code == 201:
                upload_times[response.json()["job"]["id"]] = started

        index = Index()
        kwargs = {
            "credential_store": MemoryCredentialStore(),
            "http_client": httpx.AsyncClient(transport=httpx.MockTransport(provider.handle)),
        }
        # Supported after the change; baseline deliberately uses its original runtime.
        import inspect

        if "concurrency_dir" in inspect.signature(ModelGatewayRuntime).parameters:
            kwargs["concurrency_dir"] = settings.app_paths().runtime_dir / "concurrency"
        runtime = ModelGatewayRuntime(**kwargs)
        processor = IngestionProcessor(
            storage=app.state.storage,
            files_root=settings.app_paths().files_dir,
            model_runtime=runtime,
            vector_index=index,
            config=ProcessorConfig(
                chunk_size_chars=1800,
                chunk_overlap_chars=200,
                embedding_batch_size=32,
                max_upload_bytes=settings.max_upload_bytes,
            ),
        )
        from nexus_core.knowledge import parser

        original_parse = parser.parse_document_ir

        def slow_parse(*args, **kwargs):
            time.sleep(0.05)  # Declared synthetic parser latency; actual parser still executes.
            return original_parse(*args, **kwargs)

        started = time.perf_counter()
        phase = "ingestion"
        worker_count = getattr(settings, "ingestion_concurrency", 1)

        async def consume(slot: int) -> None:
            while await processor.run_once(worker_id=f"synthetic-{slot}"):
                pass

        with patch.object(parser, "parse_document_ir", slow_parse):
            await asyncio.gather(*(consume(i) for i in range(worker_count)))
        ingestion_s = time.perf_counter() - started
        jobs = (
            await client.get("/api/v1/ingestion-jobs", params={"workspace_id": workspace})
        ).json()["items"]
        ingestion = {
            "uploads": 20,
            "http_statuses": dict(statuses),
            "accepted": len(upload_times),
            "job_statuses": dict(Counter(job["status"] for job in jobs)),
            "worker_slots": worker_count,
            "drain_s": round(ingestion_s, 3),
            "indexed_chunks": len(index.points),
            "completed_per_second": round(
                sum(job["status"] == "succeeded" for job in jobs) / ingestion_s, 2
            ),
        }
        from nexus_core.storage.models import IngestionJobAttemptModel
        from sqlalchemy import func, select

        with app.state.storage.session() as session:
            attempts = list(
                session.execute(
                    select(
                        IngestionJobAttemptModel.job_id,
                        func.count(),
                    ).group_by(IngestionJobAttemptModel.job_id)
                )
            )
            ingestion["attempts"] = sum(row[1] for row in attempts)
            ingestion["jobs_with_multiple_attempts"] = sum(row[1] > 1 for row in attempts)

        # Eight independent foreground conversations compete with twelve real durable
        # ingestion jobs through TWO ModelGatewayRuntime instances and one shared budget.
        phase = "mixed"
        conversations = [
            (await post("/api/v1/conversations", json={"workspace_id": workspace}))["id"]
            for _ in range(8)
        ]
        prior_jobs = {job["id"] for job in jobs}
        for i in range(12):
            await post(
                "/api/v1/documents/upload",
                data={"workspace_id": workspace},
                files={
                    "file": (
                        f"mixed-{i}.txt",
                        f"Distinct mixed synthetic file {i}.".encode(),
                        "text/plain",
                    ),
                },
            )
        before_rejected = provider.rejected
        started = time.perf_counter()
        with patch.object(parser, "parse_document_ir", slow_parse):
            mixed_turns, *_ = await asyncio.gather(
                asyncio.gather(*(assistant(conversation) for conversation in conversations)),
                *(consume(i) for i in range(worker_count)),
            )
        mixed_jobs = [
            job
            for job in (
                await client.get(
                    "/api/v1/ingestion-jobs",
                    params={"workspace_id": workspace},
                )
            ).json()["items"]
            if job["id"] not in prior_jobs
        ]
        mixed = {
            "assistant_requests": 8,
            "assistant_completed": sum("completed" in row[1] for row in mixed_turns),
            "assistant_statuses": dict(Counter(str(row[0]) for row in mixed_turns)),
            "ingestion_jobs": len(mixed_jobs),
            "ingestion_statuses": dict(Counter(job["status"] for job in mixed_jobs)),
            "provider_429": provider.rejected - before_rejected,
            "duration_s": round(time.perf_counter() - started, 3),
        }
        await runtime.close()
        stop.set()
        await probing
    server.should_exit = True
    await serving
    return {
        "environment": {
            "os": platform.system(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "fixture": {
            "provider_capacity": 4,
            "provider_delay_ms": 200,
            "parser_added_delay_ms": 50,
            "index": "in-memory",
            "transport": "loopback TCP HTTP",
            "data": "generated synthetic only",
        },
        "model_wave": model_result,
        "same_conversation": same_conversation,
        "ingestion": ingestion,
        "mixed": mixed,
        "health_latency": percentiles(latencies),
        "phase_health_latency": {
            name: percentiles(values) for name, values in phase_latencies.items()
        },
        "event_loop_lag": percentiles(lags),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assert-targets", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    with tempfile.TemporaryDirectory(prefix="nexus-concurrency-") as directory:
        result = asyncio.run(run(Path(directory)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if args.assert_targets:
        assert result["model_wave"]["provider_peak"] <= 4
        assert result["model_wave"]["provider_429"] == 0
        assert result["model_wave"]["statuses"].get("200", 0) >= 20
        assert set(result["model_wave"]["statuses"]) <= {"200", "429"}
        assert result["same_conversation"]["statuses"] == {"200": 1, "409": 7}
        assert result["same_conversation"]["persisted_messages"] == 2
        assert result["ingestion"]["http_statuses"] == {"201": 16, "429": 4}
        assert result["ingestion"]["job_statuses"] == {"succeeded": 16}
        assert result["ingestion"]["jobs_with_multiple_attempts"] == 0
        assert result["mixed"]["assistant_completed"] == 8
        assert result["mixed"]["ingestion_statuses"] == {"succeeded": 12}
        assert result["mixed"]["provider_429"] == 0
        assert result["phase_health_latency"]["ingestion"]["p95_ms"] < 100


if __name__ == "__main__":
    main()

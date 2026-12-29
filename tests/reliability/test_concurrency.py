from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import threading
from contextlib import aclosing
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
import uvicorn
from nexus_api.main import create_app
from nexus_core.assistant.schemas import AssistantMessageRequest
from nexus_core.assistant.service import AssistantService
from nexus_core.concurrency import CapacityError, FileSlots, ModelAdmission
from nexus_core.config import Settings
from nexus_core.knowledge.processor import IngestionProcessor
from nexus_core.knowledge.service import KnowledgeService
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.errors import ModelGatewayError
from nexus_core.model_gateway.gateway import ModelGateway, ProviderTarget
from nexus_core.model_gateway.service import ModelService
from nexus_core.retrieval.service import ModelGatewayQueryEmbedder, RetrievalService
from nexus_core.storage.models import ConversationMessageModel
from nexus_worker.main import create_worker_app


def target() -> ProviderTarget:
    return ProviderTarget("test", "openai_compatible", "http://127.0.0.1:1", 5, 0, "fake", None)


def test_process_death_releases_exclusive_owner(tmp_path: Path) -> None:
    core = Path(__file__).resolve().parents[2] / "packages/core/src"
    code = (
        "import sys,time;sys.path.insert(0,sys.argv[1]);"
        "from pathlib import Path;from nexus_core.concurrency import FileSlots;"
        "lease=FileSlots(Path(sys.argv[2])).try_acquire('worker-process');"
        "assert lease;print('ready',flush=True);time.sleep(30)"
    )
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", code, str(core), str(tmp_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == "ready"
        slots = FileSlots(tmp_path)
        assert slots.try_acquire("worker-process") is None
    finally:
        process.kill()
        process.communicate(timeout=5)
    with slots.hold("worker-process"), pytest.raises(CapacityError), slots.hold("worker-process"):
        pass


def test_shared_capacity_and_waiter_cancellation(tmp_path: Path) -> None:
    async def scenario() -> None:
        first = ModelAdmission(tmp_path, capacity=1, max_waiters=1, timeout=0.1)
        second = ModelAdmission(tmp_path, capacity=1, max_waiters=1, timeout=0.05)
        async with first.slot():
            with pytest.raises(CapacityError):
                async with second.slot():
                    pytest.fail("another process/runtime already owns the single slot")
            waiting = asyncio.create_task(second.slot().__aenter__())
            await asyncio.sleep(0.01)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            assert second.admitted == 0
        async with second.slot():
            assert second.admitted == 1
        assert second.admitted == 0

    asyncio.run(scenario())


def test_model_limit_is_shared_by_independent_processes(tmp_path: Path) -> None:
    core = Path(__file__).resolve().parents[2] / "packages/core/src"
    code = (
        "import sys,time;sys.path.insert(0,sys.argv[1]);"
        "from pathlib import Path;from nexus_core.concurrency import FileSlots;"
        "lease=FileSlots(Path(sys.argv[2])).try_acquire('model-calls',2);"
        "assert lease;print('ready',flush=True);time.sleep(30)"
    )
    processes = []
    try:
        for _ in range(2):
            process = subprocess.Popen(
                [sys.executable, "-u", "-c", code, str(core), str(tmp_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            processes.append(process)
            assert process.stdout is not None
            assert process.stdout.readline().strip() == "ready"
        assert FileSlots(tmp_path).try_acquire("model-calls", 2) is None
    finally:
        for process in processes:
            process.kill()
            process.communicate(timeout=5)
    lease = FileSlots(tmp_path).try_acquire("model-calls", 2)
    assert lease is not None
    lease.close()


def test_stream_close_and_upstream_error_release_slot(tmp_path: Path) -> None:
    async def scenario() -> None:
        admission = ModelAdmission(tmp_path, capacity=1, max_waiters=0)
        calls = 0

        def provider(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 2:
                return httpx.Response(503)
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"a"}}]}\n\n')

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            gateway = ModelGateway(client, admission=admission)
            async with aclosing(
                gateway.stream(
                    target(),
                    input_text="fake",
                    max_output_tokens=None,
                    temperature=None,
                )
            ) as stream:
                assert (await anext(stream)).type == "delta"
                assert admission.admitted == 1
            assert admission.admitted == 0
            with pytest.raises(ModelGatewayError):
                await gateway.generate(
                    target(), input_text="fake", max_output_tokens=None, temperature=None
                )
            assert admission.admitted == 0
            assert calls == 2

    asyncio.run(scenario())


def test_full_model_queue_rejects_without_upstream_call_and_cleans_cancelled_waiter(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        admission = ModelAdmission(tmp_path, capacity=1, max_waiters=1, timeout=1)
        started, finish = asyncio.Event(), asyncio.Event()
        calls = 0

        async def provider(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            started.set()
            await finish.wait()
            return httpx.Response(200, json={"choices": [{"message": {"content": "fake"}}]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            gateway = ModelGateway(client, admission=admission)

            def generate():
                return gateway.generate(
                    target(), input_text="synthetic", max_output_tokens=None, temperature=None
                )

            active = asyncio.create_task(generate())
            await started.wait()
            waiting = asyncio.create_task(generate())
            await asyncio.sleep(0.01)
            with pytest.raises(ModelGatewayError) as error:
                await generate()
            assert error.value.code == "MODEL_BUSY"
            assert calls == 1
            assert admission.waiting == 1
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            assert admission.waiting == 0
            finish.set()
            await active
            assert admission.admitted == 0

    asyncio.run(scenario())


def test_parser_thread_finishes_before_cancelled_worker_releases_ownership() -> None:
    async def scenario() -> None:
        entered, finish, exited = threading.Event(), threading.Event(), threading.Event()
        processor = object.__new__(IngestionProcessor)
        processor._preparation_lock = asyncio.Lock()

        def blocking_prepare(self, job_id):
            entered.set()
            assert finish.wait(2)
            exited.set()
            return "workspace", "document", "model", "collection", []

        with patch.object(IngestionProcessor, "_prepare_ingest", blocking_prepare):
            task = asyncio.create_task(processor._process_ingest("synthetic"))
            try:
                assert await asyncio.to_thread(entered.wait, 1)
                task.cancel()
                await asyncio.sleep(0.02)
                assert not task.done()
                task.cancel()
                await asyncio.sleep(0.02)
                assert not task.done()
            finally:
                finish.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert exited.is_set()

    asyncio.run(scenario())


async def seed(client: httpx.AsyncClient) -> tuple[str, str, str]:
    workspace = (await client.post("/api/v1/workspaces", json={"name": "Synthetic"})).json()["id"]
    provider = (
        await client.post(
            "/api/v1/model-providers",
            json={
                "name": "Fake",
                "provider_type": "openai_compatible",
                "requires_credential": False,
                "base_url": "http://127.0.0.1:1",
                "max_retries": 0,
            },
        )
    ).json()["id"]
    model = (
        await client.post(
            "/api/v1/models",
            json={
                "provider_id": provider,
                "model_key": "synthetic",
                "capabilities": {"text_generation": True, "streaming": True, "embeddings": True},
            },
        )
    ).json()["id"]
    await client.put("/api/v1/model-settings", json={"default_generation_model_id": model})
    conversation = (
        await client.post("/api/v1/conversations", json={"workspace_id": workspace})
    ).json()["id"]
    return workspace, model, conversation


def make_app(path: Path, **kwargs):
    async def provider(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.05)
        return httpx.Response(
            200,
            text=(
                'data: {"choices":[{"delta":{"content":"Synthetic answer."}}]}\n\ndata: [DONE]\n\n'
            ),
        )

    return create_app(
        Settings(profile="test", data_dir=path, **kwargs),
        credential_store=MemoryCredentialStore(),
        model_http_client=httpx.AsyncClient(transport=httpx.MockTransport(provider)),
    )


def test_cancelled_upload_joins_database_thread_before_request_closes(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = make_app(tmp_path)
        entered, finish = threading.Event(), threading.Event()
        original = KnowledgeService.upload_document

        def blocking_upload(self, **kwargs):
            entered.set()
            assert finish.wait(2)
            return original(self, **kwargs)

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            workspace, _, _ = await seed(client)
            with patch.object(KnowledgeService, "upload_document", blocking_upload):
                task = asyncio.create_task(
                    client.post(
                        "/api/v1/documents/upload",
                        data={"workspace_id": workspace},
                        files={
                            "file": ("synthetic.txt", b"cancelled synthetic upload", "text/plain")
                        },
                    )
                )
                try:
                    assert await asyncio.to_thread(entered.wait, 1)
                    task.cancel()
                    await asyncio.sleep(0.02)
                    assert not task.done()
                finally:
                    finish.set()
                with pytest.raises(asyncio.CancelledError):
                    await task
            jobs = (
                await client.get("/api/v1/ingestion-jobs", params={"workspace_id": workspace})
            ).json()["items"]
            assert len(jobs) == 1
            assert len(list((tmp_path / "files").rglob("source.txt"))) == 1

    asyncio.run(scenario())


def test_same_conversation_rejects_before_headers_and_releases(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = make_app(tmp_path)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            _, _, conversation = await seed(client)
            path = f"/api/v1/conversations/{conversation}/messages/stream"
            payload = {"query": "synthetic", "mode": "knowledge_plus_model"}
            responses = await asyncio.gather(*(client.post(path, json=payload) for _ in range(8)))
            assert sorted(response.status_code for response in responses) == [200] + [409] * 7
            assert all(
                response.headers["retry-after"] == "1"
                for response in responses
                if response.status_code == 409
            )
            thread = (await client.get(f"/api/v1/conversations/{conversation}")).json()
            assert len(thread["messages"]) == 2
            assert thread["messages"][-1]["status"] == "completed"
            assert (await client.post(path, json=payload)).status_code == 200

    asyncio.run(scenario())


def test_assistant_aclose_and_restart_leave_terminal_messages(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = make_app(tmp_path)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            _, _, conversation = await seed(client)
            with app.state.storage.session() as session:
                models = ModelService(session, app.state.model_runtime)
                service = AssistantService(
                    session,
                    models=models,
                    retrieval=RetrievalService(
                        session,
                        embedder=ModelGatewayQueryEmbedder(session, app.state.model_runtime),
                        vector_index=None,
                    ),
                )
                stream = service.stream_message(
                    conversation, AssistantMessageRequest(query="synthetic")
                )
                assert (await anext(stream)).type == "started"
                await stream.aclose()
            thread = (await client.get(f"/api/v1/conversations/{conversation}")).json()
            assert thread["messages"][-1]["status"] == "failed"
            assert thread["messages"][-1]["error_code"] == "ASSISTANT_CANCELLED"

    asyncio.run(scenario())


def test_tcp_disconnect_releases_stream_and_restart_recovers_pending(tmp_path: Path) -> None:
    async def scenario() -> None:
        closed = asyncio.Event()

        class SlowStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"delta":{"content":"Partial synthetic answer"}}]}\n\n'
                await asyncio.sleep(10)
                yield b"data: [DONE]\n\n"

            async def aclose(self) -> None:
                closed.set()

        app = create_app(
            Settings(profile="test", data_dir=tmp_path),
            credential_store=MemoryCredentialStore(),
            model_http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, stream=SlowStream()),
                )
            ),
        )
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if serving.done():
                    await serving
                await asyncio.sleep(0.01)
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}", trust_env=False
            ) as client:
                _, _, conversation = await seed(client)
                path = f"/api/v1/conversations/{conversation}/messages/stream"
                async with client.stream(
                    "POST", path, json={"query": "synthetic", "mode": "knowledge_plus_model"}
                ) as response:
                    async for line in response.aiter_lines():
                        if json.loads(line)["type"] == "delta":
                            break
                await asyncio.wait_for(closed.wait(), timeout=1)
                for _ in range(50):
                    thread = (await client.get(f"/api/v1/conversations/{conversation}")).json()
                    if thread["messages"][-1]["status"] == "failed":
                        break
                    await asyncio.sleep(0.01)
                assert thread["messages"][-1]["error_code"] == "ASSISTANT_CANCELLED"
                assert app.state.model_runtime.gateway.admission.admitted == 0
                message_id = thread["messages"][-1]["id"]
                with app.state.storage.session() as session:
                    message = session.get(ConversationMessageModel, message_id)
                    message.status = "pending"  # Simulate durable state left by abrupt termination.
                    session.commit()
        finally:
            server.should_exit = True
            await serving
        restarted = make_app(tmp_path)
        async with restarted.router.lifespan_context(restarted):
            with restarted.state.storage.session() as session:
                message = session.get(ConversationMessageModel, message_id)
                assert message.status == "failed"
                assert message.error_code == "ASSISTANT_INTERRUPTED"

    asyncio.run(scenario())


async def chunked_body():
    yield b"fake"


def test_concurrent_producers_respect_backlog_and_do_not_leave_orphans(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = make_app(tmp_path, ingestion_max_backlog=2, upload_concurrency=4)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            workspace, _, _ = await seed(client)

            async def upload(index: int):
                return await client.post(
                    "/api/v1/documents/upload",
                    data={"workspace_id": workspace},
                    files={"file": (f"{index}.txt", f"synthetic-{index}".encode(), "text/plain")},
                )

            responses = await asyncio.gather(*(upload(index) for index in range(8)))
            assert sum(response.status_code == 201 for response in responses) == 2
            assert all(response.status_code in {201, 429} for response in responses)
            files = list((tmp_path / "files").rglob("source.txt"))
            assert len(files) == 2
            oversized = await client.post(
                "/api/v1/documents/upload", headers={"content-length": str(200 * 1024 * 1024)}
            )
            assert oversized.status_code == 413
            missing = await client.post("/api/v1/documents/upload", content=chunked_body())
            assert missing.status_code == 411

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["api", "worker"])
def test_second_sidecar_cannot_recover_active_owner(tmp_path: Path, kind: str) -> None:
    async def scenario() -> None:
        first = (
            make_app(tmp_path)
            if kind == "api"
            else create_worker_app(Settings(profile="test", data_dir=tmp_path))
        )
        second = (
            make_app(tmp_path)
            if kind == "api"
            else create_worker_app(Settings(profile="test", data_dir=tmp_path))
        )
        async with first.router.lifespan_context(first):
            with pytest.raises(CapacityError):
                async with second.router.lifespan_context(second):
                    pytest.fail("another sidecar already owns this role/data directory")
        # Clean shutdown releases ownership as well as forced process death.
        async with second.router.lifespan_context(second):
            assert second.state.ready

    asyncio.run(scenario())

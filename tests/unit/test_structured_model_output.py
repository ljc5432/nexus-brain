from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from nexus_core.errors import ApiError
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.gateway import ModelGateway, ProviderTarget
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.model_gateway.schemas import ProviderType
from nexus_core.model_gateway.service import ModelService
from nexus_core.research.schemas import ResearchScopeOutput
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ModelProfileModel, ModelProviderModel


def _target(provider_type: ProviderType) -> ProviderTarget:
    return ProviderTarget(
        provider_id="provider-test",
        provider_type=provider_type,
        base_url="https://models.example/v1",
        timeout_seconds=30,
        max_retries=0,
        model_key="model-test",
        credential="credential-test",
    )


def test_openai_structured_generation_uses_responses_json_schema() -> None:
    async def scenario() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/v1/responses"
            payload = json.loads(request.content)
            response_format = payload["text"]["format"]
            assert response_format["type"] == "json_schema"
            assert response_format["name"] == "ResearchScopeOutput"
            assert response_format["strict"] is True
            assert response_format["schema"]["additionalProperties"] is False
            return httpx.Response(
                200,
                json={
                    "output_text": (
                        '{"goal":"Research S8","constraints":[],"success_criteria":["Grounded"]}'
                    ),
                    "usage": {"input_tokens": 5, "output_tokens": 8, "total_tokens": 13},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client)
            result = await gateway.generate_structured(
                _target("openai"),
                input_text="Scope this research task.",
                schema_name="ResearchScopeOutput",
                json_schema=ResearchScopeOutput.model_json_schema(),
                max_output_tokens=256,
                temperature=0.0,
            )
        assert result.usage.total_tokens == 13

    asyncio.run(scenario())


def test_openai_compatible_structured_generation_uses_json_object_with_schema_prompt() -> None:
    async def scenario() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/v1/chat/completions"
            payload = json.loads(request.content)
            assert payload["response_format"] == {"type": "json_object"}
            assert payload["messages"][0]["role"] == "system"
            system_prompt = payload["messages"][0]["content"]
            assert "Return ONLY one valid JSON object" in system_prompt
            assert "do not return an empty response" in system_prompt
            assert "ResearchScopeOutput" in system_prompt
            assert '"additionalProperties":false' in system_prompt
            assert payload["messages"][1] == {
                "role": "user",
                "content": "Scope this research task.",
            }
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"goal":"Research S8","constraints":[],'
                                    '"success_criteria":["Grounded"]}'
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 8, "total_tokens": 13},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client)
            result = await gateway.generate_structured(
                _target("openai_compatible"),
                input_text="Scope this research task.",
                schema_name="ResearchScopeOutput",
                json_schema=ResearchScopeOutput.model_json_schema(),
                max_output_tokens=256,
                temperature=0.0,
            )
        assert result.text.startswith('{"goal"')

    asyncio.run(scenario())


def _seed_model(storage: StorageRuntime, *, structured: bool) -> None:
    now = datetime.now(UTC)
    with storage.session() as session:
        session.add(
            ModelProviderModel(
                id="provider-a",
                name="Provider A",
                name_key="provider a",
                provider_type="openai_compatible",
                base_url="https://models.example/v1",
                timeout_seconds=30,
                max_retries=0,
                requires_credential=False,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            ModelProfileModel(
                id="model-a",
                provider_id="provider-a",
                model_key="model-a",
                display_name="Model A",
                can_generate=True,
                can_stream=False,
                can_embed=False,
                can_tools=False,
                can_structured_output=structured,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def test_model_service_returns_typed_structured_output(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed_model(storage, structured=True)

        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"goal":"Research S8","constraints":["Workspace only"],'
                                    '"success_criteria":["Grounded"]}'
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 8, "total_tokens": 13},
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=client,
        )
        try:
            with storage.session() as session:
                service = ModelService(session, runtime)
                result = await service.generate_structured(
                    model_id="model-a",
                    input_text="Scope this task",
                    response_model=ResearchScopeOutput,
                )
                assert isinstance(result.output, ResearchScopeOutput)
                assert result.output.constraints == ["Workspace only"]
                assert result.usage.total_tokens == 13
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_model_service_rejects_invalid_structured_payload(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed_model(storage, structured=True)

        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"goal":"missing criteria"}'}}],
                    "usage": {},
                },
            )

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        try:
            with storage.session() as session:
                service = ModelService(session, runtime)
                with pytest.raises(ApiError) as raised:
                    await service.generate_structured(
                        model_id="model-a",
                        input_text="Scope this task",
                        response_model=ResearchScopeOutput,
                    )
                assert calls == 1
                assert raised.value.code == "MODEL_STRUCTURED_OUTPUT_INVALID"
                assert raised.value.status_code == 502
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_model_service_requires_structured_output_capability(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed_model(storage, structured=False)
        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _: httpx.Response(500))
            ),
        )
        try:
            with storage.session() as session:
                service = ModelService(session, runtime)
                with pytest.raises(ApiError) as raised:
                    await service.generate_structured(
                        model_id="model-a",
                        input_text="Scope this task",
                        response_model=ResearchScopeOutput,
                    )
                assert raised.value.code == "MODEL_STRUCTURED_OUTPUT_UNSUPPORTED"
                assert raised.value.status_code == 409
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_model_service_retries_one_empty_structured_response(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed_model(storage, structured=True)
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": ""}}],
                        "usage": {
                            "prompt_tokens": 5,
                            "completion_tokens": 1,
                            "total_tokens": 6,
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"goal":"Research S8","constraints":[],'
                                    '"success_criteria":["Grounded"]}'
                                )
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 5,
                        "completion_tokens": 8,
                        "total_tokens": 13,
                    },
                },
            )

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        try:
            with storage.session() as session:
                result = await ModelService(session, runtime).generate_structured(
                    model_id="model-a",
                    input_text="Scope this task",
                    response_model=ResearchScopeOutput,
                )
            assert calls == 2
            assert result.output.goal == "Research S8"
            assert result.usage.input_tokens == 10
            assert result.usage.output_tokens == 9
            assert result.usage.total_tokens == 19
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_model_service_classifies_repeated_empty_structured_output(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed_model(storage, structured=True)
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "  "}}],
                    "usage": {},
                },
            )

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        try:
            with storage.session() as session, pytest.raises(ApiError) as raised:
                await ModelService(session, runtime).generate_structured(
                    model_id="model-a",
                    input_text="Scope this task",
                    response_model=ResearchScopeOutput,
                )
            assert calls == 2
            assert raised.value.code == "MODEL_STRUCTURED_OUTPUT_EMPTY"
            assert raised.value.status_code == 502
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

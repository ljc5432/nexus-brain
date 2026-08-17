from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from nexus_core.model_gateway.errors import ModelGatewayError
from nexus_core.model_gateway.gateway import ModelGateway, ProviderTarget, provider_endpoint
from nexus_core.model_gateway.schemas import ProviderType


def target(provider_type: ProviderType = "openai", *, retries: int = 0) -> ProviderTarget:
    return ProviderTarget(
        provider_id="provider-test",
        provider_type=provider_type,
        base_url="https://models.example/v1",
        timeout_seconds=30,
        max_retries=retries,
        model_key="model-test",
        credential="credential-test",
    )


def test_provider_endpoint_accepts_base_urls_with_or_without_v1() -> None:
    assert provider_endpoint("https://models.example", "/v1/models") == (
        "https://models.example/v1/models"
    )
    assert provider_endpoint("https://models.example/v1", "/v1/models") == (
        "https://models.example/v1/models"
    )


def test_openai_generation_and_embedding_are_normalized() -> None:
    async def scenario() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["authorization"] == "Bearer credential-test"
            if request.url.path == "/v1/responses":
                return httpx.Response(
                    200,
                    headers={"x-request-id": "provider-request-1"},
                    json={
                        "output_text": "gateway response",
                        "usage": {"input_tokens": 4, "output_tokens": 3, "total_tokens": 7},
                    },
                )
            if request.url.path == "/v1/embeddings":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"index": 0, "embedding": [0.1, 0.2]},
                            {"index": 1, "embedding": [0.3, 0.4]},
                        ],
                        "usage": {"prompt_tokens": 5, "total_tokens": 5},
                    },
                )
            raise AssertionError(f"unexpected path: {request.url.path}")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client)
            generated = await gateway.generate(
                target(),
                input_text="hello",
                max_output_tokens=None,
                temperature=None,
            )
            vectors, usage = await gateway.embed(target(), inputs=["a", "b"])

        assert generated.text == "gateway response"
        assert generated.provider_request_id == "provider-request-1"
        assert generated.usage.total_tokens == 7
        assert vectors == [[0.1, 0.2], [0.3, 0.4]]
        assert usage.input_tokens == 5

    asyncio.run(scenario())


def test_openai_compatible_generation_uses_chat_completions() -> None:
    async def scenario() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/v1/chat/completions"
            payload = json.loads(request.content)
            assert payload["messages"] == [{"role": "user", "content": "hello"}]
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "compatible response"}}],
                    "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client)
            response = await gateway.generate(
                target("openai_compatible"),
                input_text="hello",
                max_output_tokens=32,
                temperature=0.2,
            )

        assert response.text == "compatible response"
        assert response.usage.output_tokens == 3

    asyncio.run(scenario())


def test_retry_is_limited_to_retryable_provider_errors() -> None:
    async def scenario() -> None:
        calls = 0
        sleeps: list[float] = []

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(429, json={"error": {"message": "limited"}})
            return httpx.Response(200, json={"data": [{"id": "model-a"}]})

        async def fake_sleep(delay: float) -> None:
            sleeps.append(delay)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client, sleep=fake_sleep, backoff_base_seconds=0.01)
            models = await gateway.list_models(target(retries=2))

        assert models == ["model-a"]
        assert calls == 2
        assert sleeps == [0.01]

    asyncio.run(scenario())


def test_authentication_failure_is_not_retried() -> None:
    async def scenario() -> None:
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(401, json={"error": {"message": "bad credential"}})

        async def fail_if_called(_: float) -> None:
            raise AssertionError("non-retryable auth errors must not sleep/retry")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client, sleep=fail_if_called)
            with pytest.raises(ModelGatewayError) as raised:
                await gateway.list_models(target(retries=3))

        assert raised.value.code == "MODEL_AUTH_FAILED"
        assert calls == 1

    asyncio.run(scenario())


def test_openai_stream_is_normalized_into_delta_usage_completed_events() -> None:
    async def scenario() -> None:
        stream_body = "\n".join(
            [
                'data: {"type":"response.output_text.delta","delta":"Hel"}',
                "",
                'data: {"type":"response.output_text.delta","delta":"lo"}',
                "",
                'data: {"type":"response.completed","response":{"usage":'
                '{"input_tokens":1,"output_tokens":2,"total_tokens":3}}}',
                "",
            ]
        )

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/v1/responses"
            return httpx.Response(200, text=stream_body)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client)
            events = [
                event
                async for event in gateway.stream(
                    target(),
                    input_text="hello",
                    max_output_tokens=None,
                    temperature=None,
                )
            ]

        assert [event.type for event in events] == ["delta", "delta", "usage", "completed"]
        assert "".join(event.delta or "" for event in events) == "Hello"
        assert events[2].usage is not None
        assert events[2].usage.total_tokens == 3

    asyncio.run(scenario())


def test_stream_provider_error_is_normalized_without_completed_event() -> None:
    async def scenario() -> None:
        stream_body = "\n".join(
            [
                'data: {"type":"response.output_text.delta","delta":"partial"}',
                "",
                'data: {"type":"response.failed","response":{}}',
                "",
            ]
        )

        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=stream_body)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client)
            events = [
                event
                async for event in gateway.stream(
                    target(),
                    input_text="hello",
                    max_output_tokens=None,
                    temperature=None,
                )
            ]

        assert [event.type for event in events] == ["delta", "error"]
        assert events[-1].code == "MODEL_PROVIDER_ERROR"

    asyncio.run(scenario())

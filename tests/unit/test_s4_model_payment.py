from __future__ import annotations

import asyncio

import httpx
import pytest
from nexus_core.model_gateway.errors import ModelGatewayError
from nexus_core.model_gateway.gateway import ModelGateway, ProviderTarget


def test_payment_required_is_normalized_and_not_retried() -> None:
    async def scenario() -> None:
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                402,
                json={
                    "code": 30001,
                    "message": "account balance is insufficient",
                    "data": None,
                },
            )

        async def fail_if_called(_: float) -> None:
            raise AssertionError("payment errors must wait for a manual retry")

        target = ProviderTarget(
            provider_id="provider-payment",
            provider_type="openai_compatible",
            base_url="https://models.example/v1",
            timeout_seconds=30,
            max_retries=3,
            model_key="embedding-model",
            credential="credential-test",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client, sleep=fail_if_called)
            with pytest.raises(ModelGatewayError) as raised:
                await gateway.embed(target, inputs=["hello"])

        error = raised.value
        assert error.code == "MODEL_PAYMENT_REQUIRED"
        assert error.provider_status == 402
        assert error.retryable is False
        assert calls == 1

    asyncio.run(scenario())

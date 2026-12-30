from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from nexus_core.model_gateway.errors import ModelGatewayError
from nexus_core.model_gateway.gateway import ModelGateway, ProviderTarget
from nexus_core.model_gateway.request_guard import bind_request_guard
from nexus_core.research.budget import (
    ResearchBudgetLimits,
    ResearchPriceSnapshot,
    ResearchRequestBudget,
    initial_budget_state,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    ResearchModelCallAttemptModel,
    ResearchRunModel,
    WorkspaceModel,
    utc_now,
)
from sqlalchemy import select


@pytest.fixture
def budget_storage(tmp_path: Path) -> Iterator[StorageRuntime]:
    storage = StorageRuntime(tmp_path / "budget.sqlite3")
    storage.initialize()
    now = utc_now()
    with storage.session() as session:
        session.add(
            WorkspaceModel(
                id="ws", name="Budget", name_key="budget", created_at=now, updated_at=now
            )
        )
        session.flush()
        session.add(
            ConversationModel(
                id="conv", workspace_id="ws", title="Budget", created_at=now, updated_at=now
            )
        )
        session.flush()
        session.add(
            ResearchRunModel(
                id="run",
                workspace_id="ws",
                conversation_id="conv",
                query="Research goal",
                status="running",
                contract_version=2,
                created_at=now,
                updated_at=now,
                budget_state_json=initial_budget_state(),
            )
        )
        session.commit()
    yield storage
    storage.close()


def _target() -> ProviderTarget:
    return ProviderTarget(
        provider_id="provider",
        provider_type="openai_compatible",
        base_url="https://example.invalid",
        timeout_seconds=10,
        max_retries=2,
        model_key="model",
        credential=None,
    )


def _configure(storage: StorageRuntime, **kwargs: object) -> None:
    with storage.session() as session:
        run = session.get(ResearchRunModel, "run")
        assert run is not None
        run.budget_state_json = initial_budget_state(ResearchBudgetLimits.model_validate(kwargs))
        session.commit()


def _response(*, usage: bool = True) -> httpx.Response:
    value: dict[str, object] = {"choices": [{"message": {"content": "answer"}}]}
    if usage:
        value["usage"] = {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}
    return httpx.Response(200, json=value)


async def _no_sleep(_: float) -> None:
    pass


def test_physical_retry_attempts_are_persisted_and_usage_is_not_free(
    budget_storage: StorageRuntime,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429) if calls == 1 else _response()

    async def execute() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with bind_request_guard(ResearchRequestBudget(budget_storage, "run")):
                result = await ModelGateway(client, sleep=_no_sleep).generate(
                    _target(),
                    input_text="goal",
                    max_output_tokens=16,
                    temperature=0,
                )
                assert result.usage.total_tokens == 14

    asyncio.run(execute())
    with budget_storage.session() as session:
        attempts = list(session.scalars(select(ResearchModelCallAttemptModel)))
        assert len(attempts) == calls == 2
        run = session.get(ResearchRunModel, "run")
        assert run is not None
        summary = json.loads(run.budget_state_json or "{}")
        assert summary["input_tokens"] == 10
        assert summary["output_tokens"] == 4
        assert summary["monetary_cost_known"] is False


@pytest.mark.parametrize("failure", ["missing_usage", "timeout"])
def test_unknown_usage_survives_reconstruction_and_blocks_retries(
    budget_storage: StorageRuntime,
    failure: str,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if failure == "timeout":
            raise httpx.ReadTimeout("test", request=request)
        return _response(usage=False)

    async def execute() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with bind_request_guard(ResearchRequestBudget(budget_storage, "run")):
                with pytest.raises(ModelGatewayError) as raised:
                    await ModelGateway(client, sleep=_no_sleep).generate(
                        _target(),
                        input_text="goal",
                        max_output_tokens=16,
                        temperature=0,
                    )
                assert raised.value.code == "RESEARCH_USAGE_UNKNOWN"

    asyncio.run(execute())
    assert calls == 1
    restored = ResearchRequestBudget(budget_storage, "run")
    with pytest.raises(ModelGatewayError) as raised:
        restored.reserve(_target(), "/v1/chat/completions", {"max_tokens": 16})
    assert raised.value.code == "RESEARCH_USAGE_UNKNOWN"


def test_request_limit_applies_to_retry_before_the_second_http_send(
    budget_storage: StorageRuntime,
) -> None:
    _configure(budget_storage, max_requests=1)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429)

    async def execute() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with bind_request_guard(ResearchRequestBudget(budget_storage, "run")):
                with pytest.raises(ModelGatewayError) as raised:
                    await ModelGateway(client, sleep=_no_sleep).generate(
                        _target(),
                        input_text="goal",
                        max_output_tokens=16,
                        temperature=0,
                    )
                assert raised.value.code == "RESEARCH_BUDGET_EXHAUSTED"

    asyncio.run(execute())
    assert calls == 1


@pytest.mark.parametrize("corruption", [None, "broken", "[]", "{}", '{"limits":{}}'])
def test_corrupt_budget_never_resets_to_uncapped_defaults(
    budget_storage: StorageRuntime, corruption: str | None
) -> None:
    with budget_storage.session() as session:
        run = session.get(ResearchRunModel, "run")
        assert run is not None
        run.budget_state_json = corruption
        session.commit()
    with pytest.raises(ModelGatewayError) as raised:
        ResearchRequestBudget(budget_storage, "run").reserve(
            _target(), "/v1/chat/completions", {"max_tokens": 16}
        )
    assert raised.value.code == "RESEARCH_BUDGET_STATE_INVALID"
    with budget_storage.session() as session:
        assert list(session.scalars(select(ResearchModelCallAttemptModel))) == []


def test_missing_cost_limit_in_persisted_limits_is_rejected(
    budget_storage: StorageRuntime,
) -> None:
    state = json.loads(initial_budget_state())
    del state["limits"]["max_cost_yuan"]
    with budget_storage.session() as session:
        run = session.get(ResearchRunModel, "run")
        assert run is not None
        run.budget_state_json = json.dumps(state)
        session.commit()
    with pytest.raises(ModelGatewayError) as raised:
        ResearchRequestBudget(budget_storage, "run").reserve(
            _target(), "/v1/chat/completions", {"max_tokens": 16}
        )
    assert raised.value.code == "RESEARCH_BUDGET_STATE_INVALID"


def test_corrupt_settled_usage_cannot_be_reused_as_zero_cost(
    budget_storage: StorageRuntime,
) -> None:
    budget = ResearchRequestBudget(budget_storage, "run")
    attempt_id = budget.reserve(_target(), "/v1/chat/completions", {"max_tokens": 16})
    budget.settle(attempt_id, _response())
    with budget_storage.session() as session:
        attempt = session.get(ResearchModelCallAttemptModel, attempt_id)
        assert attempt is not None
        attempt.usage_json = "{}"
        session.commit()
    with pytest.raises(ModelGatewayError) as raised:
        budget.reserve(_target(), "/v1/chat/completions", {"max_tokens": 16})
    assert raised.value.code == "RESEARCH_BUDGET_STATE_INVALID"


def test_cost_cap_requires_matching_price_and_reserves_before_send(
    budget_storage: StorageRuntime,
) -> None:
    _configure(budget_storage, max_cost_yuan="0.000001")
    guard = ResearchRequestBudget(budget_storage, "run")
    with pytest.raises(ModelGatewayError) as raised:
        guard.reserve(_target(), "/v1/chat/completions", {"max_tokens": 16})
    assert raised.value.code == "RESEARCH_PRICE_REQUIRED"
    price = ResearchPriceSnapshot(
        provider_id="provider",
        model_key="model",
        base_url="https://example.invalid",
        input_yuan_per_million=Decimal(2),
        output_yuan_per_million=Decimal(3),
        snapshot_label="test-only synthetic rates",
    )
    _configure(budget_storage, max_cost_yuan="0.000001", prices=[price.model_dump(mode="json")])
    with pytest.raises(ModelGatewayError) as raised:
        guard.reserve(_target(), "/v1/chat/completions", {"max_tokens": 16})
    assert raised.value.code == "RESEARCH_BUDGET_EXHAUSTED"
    with budget_storage.session() as session:
        assert list(session.scalars(select(ResearchModelCallAttemptModel))) == []


def test_priced_usage_settles_to_actual_tokens_and_keeps_only_hashes(
    budget_storage: StorageRuntime,
) -> None:
    _configure(
        budget_storage,
        max_cost_yuan="0.1",
        prices=[
            {
                "provider_id": "provider",
                "model_key": "model",
                "base_url": "https://example.invalid",
                "input_yuan_per_million": "2",
                "output_yuan_per_million": "3",
                "snapshot_label": "test rates",
            }
        ],
    )
    guard = ResearchRequestBudget(budget_storage, "run")
    attempt = guard.reserve(
        _target(), "/v1/chat/completions", {"max_tokens": 16, "input": "private-input"}
    )
    guard.settle(attempt, _response())
    with budget_storage.session() as session:
        record = session.get(ResearchModelCallAttemptModel, attempt)
        assert record is not None
        assert record.status == "settled"
        assert record.actual_cost_micros == 32
        assert "private-input" not in (record.usage_json or "")
        run = session.get(ResearchRunModel, "run")
        assert run is not None
        assert json.loads(run.budget_state_json or "{}")["unknown_requests"] == 0


def test_cancel_between_transport_retries_prevents_new_send(budget_storage: StorageRuntime) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        with budget_storage.session() as session:
            run = session.get(ResearchRunModel, "run")
            assert run is not None
            run.cancel_requested = True
            session.commit()
        return httpx.Response(429)

    async def execute() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with bind_request_guard(ResearchRequestBudget(budget_storage, "run")):
                with pytest.raises(ModelGatewayError) as raised:
                    await ModelGateway(client, sleep=_no_sleep).generate(
                        _target(),
                        input_text="goal",
                        max_output_tokens=16,
                        temperature=0,
                    )
                assert raised.value.code == "RESEARCH_CONTROL_REQUESTED"

    asyncio.run(execute())
    assert calls == 1

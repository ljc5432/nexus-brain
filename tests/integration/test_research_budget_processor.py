from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.budget import ResearchBudgetLimits
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ResearchClaimModel,
    ResearchModelCallAttemptModel,
    ResearchRunModel,
    ResearchSubQuestionModel,
)
from sqlalchemy import select
from test_research_retrieval_worker import _seed


def test_request_budget_pauses_real_processor_and_survives_explicit_resume(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "budget-product.db")
        storage.initialize()
        _seed(storage)
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            body = json.loads(request.content)
            assert "research_scope" in body["messages"][0]["content"]
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "goal": "Explain checkpoint durability",
                                        "constraints": [],
                                        "success_criteria": ["Explain completed-work durability"],
                                    }
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
                },
            )

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with storage.session() as session:
            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="Explain durable checkpoint persistence using workspace notes.",
                        generation_model_id="structured-model",
                        contract_version=2,
                        budget=ResearchBudgetLimits(max_requests=1),
                    )
                )
                .id
            )
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "budget-checkpoints.db",
        )
        try:
            await processor.start()
            saved_attempt_id: str | None = None
            for cycle in range(2):
                assert await processor.run_once(worker_id="budget-product-test")
                assert len(requests) == 1
                with storage.session() as session:
                    run = session.get(ResearchRunModel, run_id)
                    assert run is not None
                    assert run.status == "paused"
                    assert run.quality_status == "partial"
                    assert run.stop_reason == "RESEARCH_BUDGET_EXHAUSTED"
                    assert run.scope_json is not None
                    assert run.planning_completed_at is None
                    assert run.error_code is None
                    assert json.loads(run.budget_state_json or "{}")["request_count"] == 1
                    attempts = list(session.scalars(select(ResearchModelCallAttemptModel)))
                    assert len(attempts) == 1
                    assert attempts[0].status == "settled_unpriced"
                    if saved_attempt_id is None:
                        saved_attempt_id = attempts[0].id
                    assert attempts[0].id == saved_attempt_id
                    assert list(session.scalars(select(ResearchSubQuestionModel))) == []
                    assert list(session.scalars(select(ResearchClaimModel))) == []
                # A budget pause is never immediately reclaimed by the worker loop.
                assert not await processor.run_once(worker_id="budget-product-test")
                assert len(requests) == 1
                if cycle == 0:
                    await processor.close()
                    with storage.session() as session:
                        ResearchService(session).resume_run(run_id)
                    processor = ResearchProcessor(
                        storage=storage,
                        model_runtime=runtime,
                        vector_index=None,
                        checkpoint_path=tmp_path / "budget-checkpoints.db",
                    )
                    await processor.start()
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

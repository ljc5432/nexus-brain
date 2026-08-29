from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from nexus_core.errors import ApiError
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.synthesis import ResearchSynthesisCoordinator
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    ModelProfileModel,
    ModelProviderModel,
    ResearchClaimModel,
    ResearchReportModel,
    ResearchRunModel,
    ResearchStepModel,
    WorkspaceModel,
)
from sqlalchemy import select


def _seed(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
    with storage.session() as session:
        session.add_all(
            [
                WorkspaceModel(
                    id="workspace-a",
                    name="Workspace A",
                    name_key="workspace a",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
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
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                ConversationModel(
                    id="conversation-a",
                    workspace_id="workspace-a",
                    title="Research",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                ModelProfileModel(
                    id="structured-model",
                    provider_id="provider-a",
                    model_key="structured-model",
                    display_name="Structured Model",
                    can_generate=True,
                    can_stream=False,
                    can_embed=False,
                    can_tools=False,
                    can_structured_output=True,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.flush()
        session.add(
            ResearchRunModel(
                id="run-a",
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="How should durable workspace research work?",
                status="running",
                current_step="ledger.ready",
                pause_requested=False,
                cancel_requested=False,
                generation_model_id="structured-model",
                scope_json=(
                    '{"goal":"Durability","constraints":[],"success_criteria":["Ground it"]}'
                ),
                planning_completed_at=now,
                evidence_completed_at=now,
                ledger_completed_at=now,
                report_requested=True,
                synthesis_completed_at=None,
                report_completed_at=None,
                lock_owner=None,
                locked_at=None,
                error_code=None,
                created_at=now,
                started_at=now,
                updated_at=now,
                completed_at=None,
            )
        )
        session.flush()
        session.add_all(
            [
                ResearchClaimModel(
                    id="claim-a",
                    run_id="run-a",
                    ordinal=1,
                    claim="Checkpoint persistence preserves completed work.",
                    classification="evidence_backed",
                    created_at=now,
                ),
                ResearchClaimModel(
                    id="claim-b",
                    run_id="run-a",
                    ordinal=2,
                    claim="Selected evidence is insufficient to establish restart latency.",
                    classification="insufficient_evidence",
                    created_at=now,
                ),
            ]
        )
        session.commit()


def _runtime(content_factory: Callable[[dict[str, object]], str]) -> ModelGatewayRuntime:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["max_tokens"] == 8192
        assert "research_report_synthesis" in payload["messages"][0]["content"]
        content = content_factory(payload)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def test_synthesis_persists_bounded_draft_and_is_idempotent(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        calls = 0

        def content_factory(payload: dict[str, object]) -> str:
            nonlocal calls
            calls += 1
            return json.dumps(
                {
                    "executive_summary": "The ledger supports durable checkpoint persistence.",
                    "executive_summary_claim_ids": ["claim-a"],
                    "findings": [
                        {
                            "title": "Durable checkpoints",
                            "synthesis": "Completed work is preserved by checkpoint persistence.",
                            "claim_ids": ["claim-a"],
                        }
                    ],
                    "conflicts_uncertainty": (
                        "The selected evidence is insufficient to establish restart latency."
                    ),
                    "conflicts_uncertainty_claim_ids": ["claim-b"],
                    "conclusion": "Durability is supported, while latency remains unresolved.",
                    "conclusion_claim_ids": ["claim-a", "claim-b"],
                }
            )

        runtime = _runtime(content_factory)
        coordinator = ResearchSynthesisCoordinator(storage=storage, model_runtime=runtime)
        try:
            first = await coordinator.synthesize("run-a")
            assert first.finding_count == 1
            assert first.claim_count == 2

            with storage.session() as session:
                report = session.scalar(select(ResearchReportModel))
                step = session.scalar(select(ResearchStepModel))
                assert report is not None
                assert report.report_markdown == ""
                assert report.citation_validation_json is None
                payload = json.loads(report.findings_json)
                assert payload["schema_version"] == "research-report-draft-v1"
                assert payload["conflicts_uncertainty_claim_ids"] == ["claim-b"]
                assert step is not None
                assert step.step_key == "synthesize_research_report"
                assert step.status == "completed"

            second = await coordinator.synthesize("run-a")
            assert second.report_id == first.report_id
            assert calls == 1
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_synthesis_rejects_fabricated_claim_reference(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)

        def content_factory(payload: dict[str, object]) -> str:
            return json.dumps(
                {
                    "executive_summary": "Unsupported.",
                    "executive_summary_claim_ids": ["foreign-claim"],
                    "findings": [
                        {
                            "title": "Unsupported finding",
                            "synthesis": "Unsupported content.",
                            "claim_ids": ["foreign-claim"],
                        }
                    ],
                    "conflicts_uncertainty": "Uncertainty remains.",
                    "conflicts_uncertainty_claim_ids": ["claim-b"],
                    "conclusion": "Unsupported conclusion.",
                    "conclusion_claim_ids": ["foreign-claim"],
                }
            )

        runtime = _runtime(content_factory)
        try:
            with pytest.raises(ApiError) as caught:
                await ResearchSynthesisCoordinator(
                    storage=storage,
                    model_runtime=runtime,
                ).synthesize("run-a")
            assert caught.value.code == "RESEARCH_REPORT_INVALID_CLAIM_REFERENCE"
            with storage.session() as session:
                assert session.scalar(select(ResearchReportModel)) is None
                step = session.scalar(select(ResearchStepModel))
                assert step is not None
                assert step.status == "failed"
                assert step.error_code == "RESEARCH_REPORT_INVALID_CLAIM_REFERENCE"
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_synthesis_rejects_model_authored_source_markers(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)

        def content_factory(payload: dict[str, object]) -> str:
            return json.dumps(
                {
                    "executive_summary": "A model-authored citation is forbidden [S1].",
                    "executive_summary_claim_ids": ["claim-a"],
                    "findings": [
                        {
                            "title": "Durability",
                            "synthesis": "Checkpoint persistence preserves work.",
                            "claim_ids": ["claim-a"],
                        }
                    ],
                    "conflicts_uncertainty": "Latency remains unresolved.",
                    "conflicts_uncertainty_claim_ids": ["claim-b"],
                    "conclusion": "Durability is supported.",
                    "conclusion_claim_ids": ["claim-a"],
                }
            )

        runtime = _runtime(content_factory)
        try:
            with pytest.raises(ApiError) as caught:
                await ResearchSynthesisCoordinator(
                    storage=storage,
                    model_runtime=runtime,
                ).synthesize("run-a")
            assert caught.value.code == "RESEARCH_REPORT_MODEL_CITATION_MARKER"
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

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
from nexus_core.research.schemas import ResearchReportDraftOutput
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


def _contract_output() -> ResearchReportDraftOutput:
    return ResearchReportDraftOutput.model_validate(
        {
            "executive_summary": "Persistence is supported; latency remains an inference.",
            "executive_summary_claim_ids": ["claim-a", "claim-c"],
            "findings": [
                {
                    "title": "Durability",
                    "synthesis": "Checkpoints preserve completed work.",
                    "claim_ids": ["claim-a"],
                }
            ],
            "conflicts_uncertainty": "Latency is inferred and its exact bound is unknown.",
            "conflicts_uncertainty_claim_ids": ["claim-b", "claim-c"],
            "conclusion": "Preserve checkpoints; evaluate latency before setting a bound.",
            "conclusion_claim_ids": ["claim-a", "claim-c"],
        }
    )


def _contract_claims() -> dict[str, ResearchClaimModel]:
    return {
        claim_id: ResearchClaimModel(
            id=claim_id,
            run_id="run-a",
            ordinal=ordinal,
            claim=f"Ledger claim {ordinal}.",
            classification=classification,
            created_at=datetime.now(UTC),
        )
        for ordinal, (claim_id, classification) in enumerate(
            [
                ("claim-a", "evidence_backed"),
                ("claim-b", "insufficient_evidence"),
                ("claim-c", "inference"),
            ],
            start=1,
        )
    }


@pytest.mark.parametrize("inference_location", ["uncertainty", "finding", "both"])
def test_report_contract_allows_inference_in_either_body_section(
    inference_location: str,
) -> None:
    output = _contract_output()
    if inference_location in {"finding", "both"}:
        output.findings[0].claim_ids.append("claim-c")
    if inference_location == "finding":
        output.conflicts_uncertainty_claim_ids.remove("claim-c")

    ResearchSynthesisCoordinator.validate_claim_references(
        output,
        claim_by_id=_contract_claims(),
        conflicted_claim_ids=set(),
    )


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        ("unknown", "RESEARCH_REPORT_INVALID_CLAIM_REFERENCE"),
        ("missing_fact", "RESEARCH_REPORT_FINDING_COVERAGE_MISSING"),
        ("summary_only_inference", "RESEARCH_REPORT_INFERENCE_COVERAGE_MISSING"),
        ("insufficient_as_finding", "RESEARCH_REPORT_INSUFFICIENT_AS_FINDING"),
        ("missing_insufficient", "RESEARCH_REPORT_UNCERTAINTY_COVERAGE_MISSING"),
        ("missing_conflict", "RESEARCH_REPORT_CONFLICT_COVERAGE_MISSING"),
    ],
)
def test_report_contract_keeps_unsupported_organization_rejections(
    mutation: str,
    expected_code: str,
) -> None:
    output = _contract_output()
    conflicts: set[str] = set()
    if mutation == "unknown":
        output.conclusion_claim_ids.append("foreign-claim")
    elif mutation == "missing_fact":
        output.findings[0].claim_ids = ["claim-c"]
        output.conflicts_uncertainty_claim_ids.append("claim-a")
    elif mutation == "summary_only_inference":
        output.conflicts_uncertainty_claim_ids.remove("claim-c")
    elif mutation == "insufficient_as_finding":
        output.findings[0].claim_ids.append("claim-b")
    elif mutation == "missing_insufficient":
        output.conflicts_uncertainty_claim_ids.remove("claim-b")
    elif mutation == "missing_conflict":
        conflicts.add("claim-a")

    with pytest.raises(ApiError) as caught:
        ResearchSynthesisCoordinator.validate_claim_references(
            output,
            claim_by_id=_contract_claims(),
            conflicted_claim_ids=conflicts,
        )
    assert caught.value.code == expected_code


def test_synthesis_persists_cross_finding_reuse_and_uncertainty_inference(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            session.add(_contract_claims()["claim-c"])
            session.commit()
        output = _contract_output()
        output.findings.append(output.findings[0].model_copy(deep=True))
        runtime = _runtime(lambda _: output.model_dump_json())
        try:
            result = await ResearchSynthesisCoordinator(
                storage=storage,
                model_runtime=runtime,
            ).synthesize("run-a")
            assert result.finding_count == 2
            assert result.claim_count == 3
            with storage.session() as session:
                step = session.scalar(select(ResearchStepModel))
                assert step is not None
                metadata = json.loads(step.metadata_json or "{}")
                assert metadata["claim_contract_version"] == "research-report-claims-v3"
                assert metadata["reused_finding_claim_reference_count"] == 1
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


@pytest.mark.parametrize(
    ("mutation", "expected_reason"),
    [
        ("missing_fact", "RESEARCH_REPORT_FINDING_COVERAGE_MISSING"),
        ("missing_inference", "RESEARCH_REPORT_INFERENCE_COVERAGE_MISSING"),
        ("missing_insufficient", "RESEARCH_REPORT_UNCERTAINTY_COVERAGE_MISSING"),
        ("missing_conflict", "RESEARCH_REPORT_CONFLICT_COVERAGE_MISSING"),
        ("insufficient_as_finding", "RESEARCH_REPORT_INSUFFICIENT_AS_FINDING"),
    ],
)
def test_ledger_fallback_discards_draft_and_preserves_claim_text_and_classification(
    mutation: str,
    expected_reason: str,
) -> None:
    output = _contract_output()
    output.executive_summary = "Rejected model summary must disappear."
    output.findings[0].synthesis = "Rejected model finding must disappear."
    output.conflicts_uncertainty = "Rejected model uncertainty must disappear."
    output.conclusion = "Rejected model conclusion must disappear."
    conflicts: set[str] = set()
    if mutation == "missing_fact":
        output.findings = []
    elif mutation == "missing_inference":
        output.conflicts_uncertainty_claim_ids.remove("claim-c")
    elif mutation == "missing_insufficient":
        output.conflicts_uncertainty_claim_ids.remove("claim-b")
    elif mutation == "missing_conflict":
        conflicts.add("claim-a")
    else:
        output.findings[0].claim_ids.append("claim-b")

    claims = _contract_claims()
    resolved, reason = ResearchSynthesisCoordinator.resolve_report_output(
        output,
        claim_by_id=claims,
        conflicted_claim_ids=conflicts,
    )
    assert reason == expected_reason
    rendered = resolved.model_dump_json()
    assert "Rejected model" not in rendered
    assert "deterministic_ledger_fallback" in resolved.executive_summary
    assert resolved.findings[0].synthesis == claims["claim-a"].claim
    assert resolved.findings[0].claim_ids == ["claim-a"]
    assert claims["claim-b"].claim in resolved.conflicts_uncertainty
    assert claims["claim-c"].claim in resolved.conflicts_uncertainty
    assert "台账证据不足" in resolved.conflicts_uncertainty
    assert "台账推断 (未核实)" in resolved.conflicts_uncertainty
    if conflicts:
        assert claims["claim-a"].claim in resolved.conflicts_uncertainty
        assert "存在冲突" in resolved.conflicts_uncertainty
    ResearchSynthesisCoordinator.validate_claim_references(
        resolved,
        claim_by_id=claims,
        conflicted_claim_ids=conflicts,
    )


@pytest.mark.parametrize("unsafe_content", ["unknown_id", "model_marker", "ledger_marker"])
def test_ledger_fallback_does_not_bypass_unsafe_references_or_markers(
    unsafe_content: str,
) -> None:
    output = _contract_output()
    output.findings = []
    claims = _contract_claims()
    if unsafe_content == "unknown_id":
        output.conclusion_claim_ids.append("foreign-claim")
        expected = "RESEARCH_REPORT_INVALID_CLAIM_REFERENCE"
    elif unsafe_content == "model_marker":
        output.conclusion += " [S99]"
        expected = "RESEARCH_REPORT_MODEL_CITATION_MARKER"
    else:
        claims["claim-a"].claim += " [S99]"
        expected = "RESEARCH_REPORT_MODEL_CITATION_MARKER"
    with pytest.raises(ApiError) as caught:
        ResearchSynthesisCoordinator.resolve_report_output(
            output,
            claim_by_id=claims,
            conflicted_claim_ids=set(),
        )
    assert caught.value.code == expected
    if unsafe_content == "ledger_marker":
        assert caught.value.details == {
            "assembly_mode": "deterministic_ledger_fallback",
            "fallback_reason": "RESEARCH_REPORT_FINDING_COVERAGE_MISSING",
        }


@pytest.mark.parametrize("overflow", ["long_fact", "long_uncertainty", "too_many_findings"])
def test_ledger_fallback_rejects_overflow_instead_of_truncating(overflow: str) -> None:
    output = _contract_output()
    output.findings = []
    claims = _contract_claims()
    if overflow == "long_fact":
        claims["claim-a"].claim = "x" * 3001 + " tail qualifier"
    elif overflow == "long_uncertainty":
        claims["claim-b"].claim = "x" * 4000
    else:
        for ordinal in range(4, 12):
            claim_id = f"claim-{ordinal}"
            claims[claim_id] = ResearchClaimModel(
                id=claim_id,
                run_id="run-a",
                ordinal=ordinal,
                claim=f"Fact {ordinal}: " + "x" * 1600,
                classification="evidence_backed",
                created_at=datetime.now(UTC),
            )
        claims["claim-a"].claim = "x" * 1600
    with pytest.raises(ApiError) as caught:
        ResearchSynthesisCoordinator.resolve_report_output(
            output,
            claim_by_id=claims,
            conflicted_claim_ids=set(),
        )
    assert caught.value.code == "RESEARCH_REPORT_LEDGER_FALLBACK_LIMIT_EXCEEDED"
    assert caught.value.details is not None
    assert caught.value.details["assembly_mode"] == "deterministic_ledger_fallback"
    assert caught.value.details["fallback_reason"] == "RESEARCH_REPORT_FINDING_COVERAGE_MISSING"


@pytest.mark.parametrize("model_places_insufficient_as_finding", [False, True])
def test_all_insufficient_ledger_can_be_delivered_without_fabricating_facts(
    tmp_path: Path,
    model_places_insufficient_as_finding: bool,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            claim = session.get(ResearchClaimModel, "claim-a")
            assert claim is not None
            claim.classification = "insufficient_evidence"
            session.commit()
        output = _contract_output()
        output.executive_summary_claim_ids = ["claim-a", "claim-b"]
        output.conclusion_claim_ids = ["claim-a", "claim-b"]
        output.conflicts_uncertainty_claim_ids = ["claim-a", "claim-b"]
        if not model_places_insufficient_as_finding:
            output.findings = []
        calls = 0

        def content_factory(_: dict[str, object]) -> str:
            nonlocal calls
            calls += 1
            return output.model_dump_json()

        runtime = _runtime(content_factory)
        try:
            result = await ResearchSynthesisCoordinator(
                storage=storage, model_runtime=runtime
            ).synthesize("run-a")
            assert result.finding_count == 0
            assert calls == 1
            with storage.session() as session:
                report = session.scalar(select(ResearchReportModel))
                step = session.scalar(select(ResearchStepModel))
                assert report is not None and step is not None
                assert json.loads(report.findings_json)["findings"] == []
                metadata = json.loads(step.metadata_json or "{}")
                assert metadata["semantic_support"] == "not_assessed"
                if model_places_insufficient_as_finding:
                    assert metadata["assembly_mode"] == "deterministic_ledger_fallback"
                    assert metadata["fallback_reason"] == "RESEARCH_REPORT_INSUFFICIENT_AS_FINDING"
                    assert metadata["original_draft"] == output.model_dump(mode="json")
                    assert "deterministic_ledger_fallback" in report.executive_summary
                else:
                    assert metadata["assembly_mode"] == "model_synthesis"
                    assert metadata["fallback_reason"] is None
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_synthesis_sends_complete_long_claim_and_audits_unrenderable_fallback(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        original_claim = "x" * 3490 + " END: only under this qualification."
        with storage.session() as session:
            claim = session.get(ResearchClaimModel, "claim-a")
            assert claim is not None
            claim.claim = original_claim
            session.commit()
        output = _contract_output()
        output.executive_summary_claim_ids = ["claim-a"]
        output.conclusion_claim_ids = ["claim-a", "claim-b"]
        output.conflicts_uncertainty_claim_ids = ["claim-b"]
        output.findings = []
        calls = 0

        def content_factory(payload: dict[str, object]) -> str:
            nonlocal calls
            calls += 1
            assert original_claim in json.dumps(payload)
            return output.model_dump_json()

        runtime = _runtime(content_factory)
        try:
            with pytest.raises(ApiError) as caught:
                await ResearchSynthesisCoordinator(
                    storage=storage, model_runtime=runtime
                ).synthesize("run-a")
            assert caught.value.code == "RESEARCH_REPORT_LEDGER_FALLBACK_LIMIT_EXCEEDED"
            assert calls == 1
            with storage.session() as session:
                assert session.scalar(select(ResearchReportModel)) is None
                step = session.scalar(select(ResearchStepModel))
                assert step is not None and step.status == "failed"
                metadata = json.loads(step.metadata_json or "{}")
                assert metadata["assembly_mode"] == "deterministic_ledger_fallback"
                assert metadata["fallback_reason"] == "RESEARCH_REPORT_FINDING_COVERAGE_MISSING"
                assert metadata["original_draft"] == output.model_dump(mode="json")
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

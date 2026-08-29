from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    DocumentChunkModel,
    DocumentModel,
    ModelProfileModel,
    ModelProviderModel,
    ResearchClaimEvidenceModel,
    ResearchClaimModel,
    ResearchEvidenceItemModel,
    ResearchEvidenceLinkModel,
    ResearchReportModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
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
                DocumentModel(
                    id="document-a",
                    workspace_id="workspace-a",
                    title="Research Runtime Notes",
                    original_filename="runtime.md",
                    media_type="text/markdown",
                    content_hash="d" * 64,
                    file_size=2000,
                    status="ready",
                    chunk_count=2,
                    embedding_model_id=None,
                    qdrant_collection=None,
                    embedding_dimensions=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
            ]
        )
        session.flush()
        texts = [
            "Durable state uses checkpoint persistence so completed work survives worker restarts.",
            (
                "Workspace isolation constrains every retrieval query and source "
                "to the active workspace."
            ),
        ]
        session.add_all(
            [
                DocumentChunkModel(
                    id=f"chunk-{index}",
                    document_id="document-a",
                    workspace_id="workspace-a",
                    chunk_index=index,
                    text=text,
                    content_hash=str(index + 1) * 64,
                    char_count=len(text),
                    metadata_json=json.dumps(
                        {
                            "pages": [index + 1],
                            "element_ids": [f"element-{index}"],
                            "heading_path": ["Research Runtime"],
                        }
                    ),
                    created_at=now,
                    updated_at=now,
                )
                for index, text in enumerate(texts)
            ]
        )
        session.commit()


def _runtime(calls: list[str]) -> ModelGatewayRuntime:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        prompt = payload["messages"][0]["content"]
        if "research_scope" in prompt:
            calls.append("scope")
            content = (
                '{"goal":"Research durability and isolation",'
                '"constraints":["Workspace evidence only"],'
                '"success_criteria":["Ground every finding"]}'
            )
        elif "research_evidence_ledger" in prompt:
            calls.append("ledger")
            user_prompt = payload["messages"][1]["content"]
            evidence_ids = list(dict.fromkeys(re.findall(r'"evidence_id":"([^"]+)"', user_prompt)))
            assert len(evidence_ids) >= 2
            content = json.dumps(
                {
                    "claims": [
                        {
                            "claim": "Durable checkpoints preserve completed work.",
                            "classification": "evidence_backed",
                            "supporting_evidence_ids": [evidence_ids[0]],
                            "conflicting_evidence_ids": [],
                        },
                        {
                            "claim": "Workspace isolation constrains retrieval sources.",
                            "classification": "evidence_backed",
                            "supporting_evidence_ids": [evidence_ids[1]],
                            "conflicting_evidence_ids": [],
                        },
                    ]
                }
            )
        elif "research_report_synthesis" in prompt:
            calls.append("synthesis")
            user_prompt = payload["messages"][1]["content"]
            claim_ids = list(dict.fromkeys(re.findall(r'"claim_id":"([^"]+)"', user_prompt)))
            assert len(claim_ids) == 2
            content = json.dumps(
                {
                    "executive_summary": (
                        "Durable checkpoints and workspace isolation are the two validated "
                        "research findings."
                    ),
                    "executive_summary_claim_ids": claim_ids,
                    "findings": [
                        {
                            "title": "Durable execution",
                            "synthesis": "Completed work survives worker restarts.",
                            "claim_ids": [claim_ids[0]],
                        },
                        {
                            "title": "Workspace isolation",
                            "synthesis": "Retrieval remains bound to the active workspace.",
                            "claim_ids": [claim_ids[1]],
                        },
                    ],
                    "conflicts_uncertainty": "No conflict is present in the validated ledger.",
                    "conflicts_uncertainty_claim_ids": [],
                    "conclusion": (
                        "The validated ledger supports a durable and workspace-isolated "
                        "research design."
                    ),
                    "conclusion_claim_ids": claim_ids,
                }
            )
        else:
            calls.append("decompose")
            content = (
                '{"sub_questions":['
                '{"question":"What durable state checkpoint persistence exists?",'
                '"purpose":"Find durability evidence.",'
                '"retrieval_query":"durable checkpoint persistence completed work"},'
                '{"question":"How is workspace isolation enforced for retrieval?",'
                '"purpose":"Find isolation evidence.",'
                '"retrieval_query":"workspace isolation retrieval sources"}'
                "]}"
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def test_planning_checkpoint_resumes_into_retrieval_and_evidence_boundary(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="How should durable workspace-isolated research work?",
                        generation_model_id="structured-model",
                    )
                )
                .id
            )

        calls: list[str] = []
        runtime = _runtime(calls)
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()

            # First worker claim stops at the durable planning boundary.
            assert await processor.run_once(worker_id="worker-test") is True
            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.current_step == "planning.ready"
                assert run.planning_completed_at is not None
                assert run.evidence_completed_at is None

            # Second claim resumes the same checkpoint and performs all sub-question retrievals.
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose"]
            assert await processor.graph.has_checkpoint(run_id) is True

            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.status == "pending"
                assert run.current_step == "evidence.ready"
                assert run.evidence_completed_at is not None
                assert run.ledger_completed_at is None

            # Third claim resumes the evidence checkpoint and builds the validated claim ledger.
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger"]
            assert await processor.graph.has_checkpoint(run_id) is True

            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.status == "pending"
                assert run.current_step == "ledger.ready"
                assert run.evidence_completed_at is not None
                assert run.ledger_completed_at is not None
                assert run.synthesis_completed_at is None

            # Fourth claim resumes from ledger.ready and persists the structured report draft.
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger", "synthesis"]
            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.status == "pending"
                assert run.current_step == "synthesis.ready"
                assert run.synthesis_completed_at is not None
                assert run.report_completed_at is None

            # Fifth claim validates citations deterministically and completes the report.
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger", "synthesis"]
            assert await processor.run_once(worker_id="worker-test") is False

            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.status == "completed"
                assert run.current_step == "report.ready"
                assert run.report_completed_at is not None
                assert run.completed_at is not None

                questions = list(
                    session.scalars(
                        select(ResearchSubQuestionModel)
                        .where(ResearchSubQuestionModel.run_id == run_id)
                        .order_by(ResearchSubQuestionModel.ordinal.asc())
                    )
                )
                assert len(questions) == 2
                assert all(question.status == "completed" for question in questions)
                traces = [
                    json.loads(question.retrieval_trace_json or "{}") for question in questions
                ]
                assert all(
                    trace.get("trace", {}).get("strategy_id") == "hybrid-rrf-v1" for trace in traces
                )
                assert all(
                    trace.get("trace", {}).get("dense_error_code") is None for trace in traces
                )

                evidence = list(
                    session.scalars(
                        select(ResearchEvidenceItemModel).where(
                            ResearchEvidenceItemModel.run_id == run_id
                        )
                    )
                )
                links = list(session.scalars(select(ResearchEvidenceLinkModel)))
                assert len(evidence) == 2
                assert len(links) == 3
                assert {item.document_id for item in evidence} == {"document-a"}
                assert {item.workspace_id for item in evidence} == {"workspace-a"}

                links_by_question = {question.id: [] for question in questions}
                for link in links:
                    links_by_question[link.sub_question_id].append(link)

                assert [len(links_by_question[question.id]) for question in questions] == [2, 1]
                assert len({link.evidence_id for link in links}) == 2
                assert (
                    len(
                        {link.evidence_id for link in links_by_question[questions[0].id]}
                        & {link.evidence_id for link in links_by_question[questions[1].id]}
                    )
                    == 1
                )

                claims = list(
                    session.scalars(
                        select(ResearchClaimModel)
                        .where(ResearchClaimModel.run_id == run_id)
                        .order_by(ResearchClaimModel.ordinal.asc())
                    )
                )
                claim_links = list(session.scalars(select(ResearchClaimEvidenceModel)))
                assert len(claims) == 2
                assert all(claim.classification == "evidence_backed" for claim in claims)
                assert len(claim_links) == 2
                assert {link.relation for link in claim_links} == {"support"}

                report = session.scalar(
                    select(ResearchReportModel).where(ResearchReportModel.run_id == run_id)
                )
                assert report is not None
                assert report.citation_validation_json is not None
                assert "## Executive Summary" in report.report_markdown
                assert "## Findings" in report.report_markdown
                assert "## Evidence" in report.report_markdown
                assert "## Conflicts / Uncertainty" in report.report_markdown
                assert "## Conclusion" in report.report_markdown
                assert "## Sources" in report.report_markdown
                assert "[S1]" in report.report_markdown
                assert "[S2]" in report.report_markdown
                validation = json.loads(report.citation_validation_json)
                assert validation["status"] == "passed"
                assert validation["source_count"] == 2
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_cancel_from_ledger_boundary_prevents_report_model_call(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="How should durable workspace-isolated research work?",
                        generation_model_id="structured-model",
                    )
                )
                .id
            )

        calls: list[str] = []
        runtime = _runtime(calls)
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-test") is True
            assert await processor.run_once(worker_id="worker-test") is True
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger"]

            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.current_step == "ledger.ready"
                cancelled = ResearchService(session).request_cancel(
                    run_id,
                    workspace_id="workspace-a",
                )
                assert cancelled.status == "cancelled"

            assert await processor.run_once(worker_id="worker-test") is False
            assert calls == ["scope", "decompose", "ledger"]
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_pause_resume_from_ledger_boundary_does_not_repeat_completed_model_calls(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="How should durable workspace-isolated research work?",
                        generation_model_id="structured-model",
                    )
                )
                .id
            )

        calls: list[str] = []
        runtime = _runtime(calls)
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-test") is True
            assert await processor.run_once(worker_id="worker-test") is True
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger"]

            with storage.session() as session:
                paused = ResearchService(session).request_pause(
                    run_id,
                    workspace_id="workspace-a",
                )
                assert paused.status == "paused"
                assert paused.current_step == "ledger.ready"

            assert await processor.run_once(worker_id="worker-test") is False
            assert calls == ["scope", "decompose", "ledger"]

            with storage.session() as session:
                resumed = ResearchService(session).resume_run(
                    run_id,
                    workspace_id="workspace-a",
                )
                assert resumed.status == "pending"

            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger", "synthesis"]
            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.current_step == "synthesis.ready"
                assert run.synthesis_completed_at is not None

            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger", "synthesis"]
            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.status == "completed"
                assert run.current_step == "report.ready"
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_recover_interrupted_run_preserves_completed_work_and_requeues_running_question(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="How should durable workspace-isolated research work?",
                        generation_model_id="structured-model",
                    )
                )
                .id
            )

        calls: list[str] = []
        runtime = _runtime(calls)
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose"]

            now = datetime.now(UTC)
            with storage.session() as session:
                questions = list(
                    session.scalars(
                        select(ResearchSubQuestionModel)
                        .where(ResearchSubQuestionModel.run_id == run_id)
                        .order_by(ResearchSubQuestionModel.ordinal.asc())
                    )
                )
                assert len(questions) == 2
                questions[0].status = "completed"
                questions[1].status = "running"
                session.add(
                    ResearchStepModel(
                        id="interrupted-step",
                        run_id=run_id,
                        step_key=f"retrieve:{questions[1].id}",
                        status="running",
                        attempt_no=1,
                        started_at=now,
                        completed_at=None,
                        error_code=None,
                        metadata_json=None,
                    )
                )
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                run.status = "running"
                run.current_step = f"retrieve:{questions[1].id}"
                run.lock_owner = "dead-worker"
                run.locked_at = now
                session.commit()

            assert processor.recover_interrupted_runs() == 1

            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                questions = list(
                    session.scalars(
                        select(ResearchSubQuestionModel)
                        .where(ResearchSubQuestionModel.run_id == run_id)
                        .order_by(ResearchSubQuestionModel.ordinal.asc())
                    )
                )
                step = session.get(ResearchStepModel, "interrupted-step")
                assert run is not None
                assert run.status == "pending"
                assert run.error_code == "RESEARCH_INTERRUPTED"
                assert run.lock_owner is None
                assert run.locked_at is None
                assert questions[0].status == "completed"
                assert questions[1].status == "pending"
                assert step is not None
                assert step.status == "failed"
                assert step.error_code == "RESEARCH_INTERRUPTED"
                assert step.completed_at is not None
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_cancel_request_wins_race_with_inflight_ledger_model_failure(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="How should durable workspace-isolated research work?",
                        generation_model_id="structured-model",
                    )
                )
                .id
            )

        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            prompt = payload["messages"][0]["content"]
            if "research_scope" in prompt:
                calls.append("scope")
                content = (
                    '{"goal":"Research durability and isolation",'
                    '"constraints":["Workspace evidence only"],'
                    '"success_criteria":["Ground every finding"]}'
                )
            elif "research_evidence_ledger" in prompt:
                calls.append("ledger")
                # Simulate the real race: cancellation arrives while the provider request is
                # already in flight, then the provider returns an invalid structured payload.
                with storage.session() as session:
                    run = session.get(ResearchRunModel, run_id)
                    assert run is not None
                    assert run.status == "running"
                    requested = ResearchService(session).request_cancel(
                        run_id,
                        workspace_id="workspace-a",
                    )
                    assert requested.cancel_requested is True
                    assert requested.status == "running"
                content = "not valid json"
            else:
                calls.append("decompose")
                content = (
                    '{"sub_questions":['
                    '{"question":"What durable state checkpoint persistence exists?",'
                    '"purpose":"Find durability evidence.",'
                    '"retrieval_query":"durable checkpoint persistence completed work"},'
                    '{"question":"How is workspace isolation enforced for retrieval?",'
                    '"purpose":"Find isolation evidence.",'
                    '"retrieval_query":"workspace isolation retrieval sources"}'
                    "]}"
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()

            # Planning checkpoint.
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose"]

            # Retrieval/evidence checkpoint.
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose"]

            # Ledger call observes the cancellation race and returns invalid structured output.
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose", "ledger"]

            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.cancel_requested is True
                assert run.status == "cancelled"
                assert run.current_step == "cancelled"
                assert run.error_code is None
                assert run.completed_at is not None
                assert run.lock_owner is None

                ledger_steps = list(
                    session.scalars(
                        select(ResearchStepModel)
                        .where(
                            ResearchStepModel.run_id == run_id,
                            ResearchStepModel.step_key == "build_evidence_ledger",
                        )
                        .order_by(ResearchStepModel.attempt_no.asc())
                    )
                )
                assert len(ledger_steps) == 1
                assert ledger_steps[0].status == "cancelled"
                assert ledger_steps[0].error_code is None

                unfinished_steps = list(
                    session.scalars(
                        select(ResearchStepModel).where(
                            ResearchStepModel.run_id == run_id,
                            ResearchStepModel.status.in_(("pending", "running")),
                        )
                    )
                )
                unfinished_questions = list(
                    session.scalars(
                        select(ResearchSubQuestionModel).where(
                            ResearchSubQuestionModel.run_id == run_id,
                            ResearchSubQuestionModel.status.in_(("pending", "running")),
                        )
                    )
                )
                assert unfinished_steps == []
                assert unfinished_questions == []
                assert (
                    session.scalar(
                        select(ResearchReportModel).where(ResearchReportModel.run_id == run_id)
                    )
                    is None
                )

            assert await processor.run_once(worker_id="worker-test") is False
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

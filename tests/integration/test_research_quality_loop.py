from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentModel,
    ResearchArtifactVersionModel,
    ResearchClaimModel,
    ResearchReportModel,
    ResearchRunModel,
    utc_now,
)
from sqlalchemy import select
from test_research_retrieval_worker import _seed


@pytest.mark.parametrize(
    "mode", ["supported", "gap", "increment", "bad_quote", "report_repair", "report_rejected"]
)
def test_v2_product_workflow_is_bounded_and_preserves_review_boundaries(
    tmp_path: Path, mode: str
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "quality.db")
        storage.initialize()
        _seed(storage)
        if mode == "increment":
            with storage.session() as session:
                document = session.get(DocumentModel, "document-a")
                chunk = session.get(DocumentChunkModel, "chunk-0")
                assert document is not None and chunk is not None
                doc_values = {
                    column.name: getattr(document, column.name)
                    for column in DocumentModel.__table__.columns
                }
                doc_values.update(
                    id="document-b",
                    title="Latency notes",
                    original_filename="latency.md",
                    chunk_count=1,
                    content_hash="b" * 64,
                )
                session.add(DocumentModel(**doc_values))
                session.flush()
                text = "Latency measurements show restart duration is thirty seconds."
                values = {
                    column.name: getattr(chunk, column.name)
                    for column in DocumentChunkModel.__table__.columns
                }
                values.update(
                    id="latency-chunk",
                    document_id="document-b",
                    text=text,
                    char_count=len(text),
                    chunk_index=0,
                )
                session.add(DocumentChunkModel(**values))
                session.commit()
        calls: list[str] = []
        review_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal review_count
            body = json.loads(request.content)
            prompt = body["messages"][0]["content"]
            user = body["messages"][-1]["content"]
            if "research_scope" in prompt:
                calls.append("scope")
                output = {
                    "goal": "Explain checkpoint durability",
                    "constraints": [],
                    "success_criteria": ["Explain completed-work durability"],
                    "given_facts": ["Only workspace notes are available"],
                    "assumptions": [],
                    "unknowns": [],
                }
            elif "research_decomposition" in prompt:
                calls.append("plan")
                output = {
                    "sub_questions": [
                        {
                            "question": "Explain durable checkpoint persistence.",
                            "purpose": "Find durability mechanism",
                            "retrieval_query": "durable checkpoint persistence",
                            "criterion_ids": ["C01"],
                            "expected_output": "Mechanism and limitations",
                        }
                    ]
                }
            elif "research_evidence_ledger" in prompt:
                calls.append("ledger")
                evidence_ids = re.findall(r'"evidence_id":"([^"]+)"', user)
                claim_text = "Durable checkpoint persistence preserves completed work."
                if mode == "increment" and calls.count("ledger") == 2:
                    catalogue = json.JSONDecoder().raw_decode(
                        user.split("Canonical workspace evidence JSON:\n")[-1]
                    )[0]
                    evidence_ids = [
                        item["evidence_id"]
                        for item in catalogue
                        if item["document_id"] == "document-b"
                    ]
                    assert evidence_ids, "Supplemental source did not reach the new ledger input"
                    claim_text = "Measured restart duration is thirty seconds."
                output = {
                    "claims": [
                        {
                            "claim": claim_text,
                            "classification": "evidence_backed",
                            "supporting_evidence_ids": [evidence_ids[0]],
                            "conflicting_evidence_ids": [],
                        }
                    ]
                }
            elif "research_evidence_assessment" in prompt:
                calls.append("assessment")
                data = json.loads(user.split("\n")[-1])
                claim = data["claims"][0]
                evidence_id = claim["supporting_evidence_ids"][0]
                excerpt = next(
                    item["text"] for item in data["evidence"] if item["evidence_id"] == evidence_id
                )
                output = {
                    "criteria": [
                        {
                            "criterion_id": "C01",
                            "status": "partial"
                            if mode == "gap"
                            or (mode == "increment" and calls.count("assessment") == 1)
                            else "sufficient",
                            "claim_ids": [claim["claim_id"]],
                            "reason": "Need one additional isolation check"
                            if mode == "gap"
                            else "Required mechanism is covered",
                        }
                    ],
                    "support_checks": [
                        {
                            "claim_id": claim["claim_id"],
                            "status": "supported",
                            "evidence_id": evidence_id,
                            "supporting_quote": "Invented quote absent from the source"
                            if mode == "bad_quote"
                            else excerpt,
                            "reason": "Compare the exact source statement",
                        }
                    ],
                    "gap_queries": [
                        {
                            "sub_question_id": data["tasks"][0]["sub_question_id"],
                            "criterion_id": "C01",
                            "query": "latency measurements restart duration thirty seconds"
                            if mode == "increment"
                            else "workspace isolation retrieval sources",
                        }
                    ]
                    if mode == "gap" or (mode == "increment" and calls.count("assessment") == 1)
                    else [],
                }
            elif "research_report_synthesis" in prompt:
                calls.append("synthesis")
                claims = json.loads(user.split("Validated claim ledger JSON:\n")[-1])
                ids = [item["claim_id"] for item in claims]
                positives = [item for item in claims if item["classification"] == "evidence_backed"]
                output = {
                    "executive_summary": "The available ledger is summarized below.",
                    "executive_summary_claim_ids": ids,
                    "findings": [
                        {
                            "title": "Durability",
                            "synthesis": item["claim"],
                            "claim_ids": [item["claim_id"]],
                        }
                        for item in positives
                    ],
                    "conflicts_uncertainty": "Unresolved points require source checking.",
                    "conflicts_uncertainty_claim_ids": [
                        item["claim_id"]
                        for item in claims
                        if item["classification"] == "insufficient_evidence"
                    ],
                    "conclusion": "Use only the qualified ledger findings.",
                    "conclusion_claim_ids": ids,
                }
            elif "research_report_semantic_review" in prompt:
                calls.append("report_review")
                review_count += 1
                data = json.loads(user.split("\n")[-1])
                rejected = mode == "report_rejected" or (
                    mode == "report_repair" and review_count == 1
                )
                output = {
                    "status": "unsupported" if rejected else "supported",
                    "issues": ["Needs narrower wording"] if rejected else [],
                    "revised_report": data["report"]
                    if mode == "report_repair" and review_count == 1
                    else None,
                }
            else:
                calls.append("rewrite")
                output = {"queries": []}
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(output)}}],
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
                        query=(
                            "Explain durable checkpoint persistence using workspace notes. "
                            "The literal marker [S999] belongs to the user request."
                        ),
                        generation_model_id="structured-model",
                        contract_version=2,
                    )
                )
                .id
            )
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "checkpoints.db",
        )
        try:
            await processor.start()
            restarted = False
            for _ in range(12):
                if not await processor.run_once(worker_id="quality-test"):
                    break
                if mode == "increment" and not restarted:
                    with storage.session() as session:
                        saved = session.get(ResearchRunModel, run_id)
                        restart_at_supplement = (
                            saved is not None
                            and saved.repair_round == 1
                            and saved.current_step == "evidence.ready"
                            and calls.count("ledger") == 1
                        )
                    if restart_at_supplement:
                        await processor.close()
                        processor = ResearchProcessor(
                            storage=storage,
                            model_runtime=runtime,
                            vector_index=None,
                            checkpoint_path=tmp_path / "checkpoints.db",
                        )
                        await processor.start()
                        restarted = True
            with storage.session() as session:
                detail = ResearchService(session).get_detail(run_id)
                assert detail.run.status == "completed", (
                    detail.run.error_code,
                    detail.run.current_step,
                    calls,
                    [(step.step_key, step.error_code) for step in detail.steps],
                )
                assert detail.run.contract_version == 2
                assert detail.run.retrieval_query_count <= 16
                assert detail.report is not None
                assert detail.report.evidence_revision == detail.run.evidence_revision
                assert detail.report.semantic_review_json is not None
                assert "independent_correctness" in detail.report.semantic_review_json
                assert (
                    json.loads(detail.report.citation_validation_json)["semantic_support"]
                    == "not_assessed"
                )
                if mode == "gap":
                    assert detail.run.repair_round == 1
                    assert detail.run.supplemental_query_count == 1
                    assert detail.run.retrieval_query_count == 3
                    assert (
                        calls.count("assessment") == 1
                    )  # No evidence increment, no endless review.
                    assert detail.run.stop_reason == "NO_NEW_EVIDENCE"
                if mode == "bad_quote":
                    assert detail.claims[0].classification == "insufficient_evidence"
                    assert detail.sub_questions[0].outcome_status != "sufficient"
                if mode == "increment":
                    assert restarted
                    assert calls.count("scope") == calls.count("plan") == 1
                    assert calls.count("rewrite") == 0
                    assert calls.count("ledger") == 2
                    assert calls.count("assessment") == 2
                    assert detail.run.repair_round == 1
                    assert detail.run.evidence_revision >= 2
                    assert "thirty seconds" in detail.report.report_markdown
                    assert any(
                        source["document_id"] == "document-b"
                        for source in json.loads(detail.report.citation_validation_json)["sources"]
                    )
                    archived = list(
                        session.scalars(
                            select(ResearchArtifactVersionModel).where(
                                ResearchArtifactVersionModel.run_id == run_id
                            )
                        )
                    )
                    assert {item.kind for item in archived} >= {"ledger", "assessment"}
                    assert all(
                        item.evidence_revision < detail.report.evidence_revision
                        for item in archived
                    )
                if mode == "report_repair":
                    assert review_count == 2
                    assert json.loads(detail.report.semantic_review_json)["repair_count"] == 1
                if mode == "report_rejected":
                    assert detail.run.quality_status == "partial"
                    assert detail.run.stop_reason == "REPORT_SEMANTIC_REVIEW_INCOMPLETE"
                    assert "部分成果" in detail.report.executive_summary
            before = list(calls)
            assert not await processor.run_once(worker_id="quality-test")
            assert calls == before
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_changed_evidence_archives_ledger_and_report_before_reuse(tmp_path: Path) -> None:
    from nexus_core.research.repository import ResearchClaimRepository
    from nexus_core.research.versions import invalidate_derived_artifacts

    storage = StorageRuntime(tmp_path / "versions.db")
    storage.initialize()
    _seed(storage)
    with storage.session() as session:
        created = ResearchService(session).create_run(
            ResearchRunCreate(
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="Explain durable checkpoint persistence",
                generation_model_id="structured-model",
                contract_version=2,
            )
        )
        run = session.get(ResearchRunModel, created.id)
        assert run is not None
        run.contract_version = 2
        run.ledger_revision = 1
        run.evidence_revision = 2
        run.assessment_json = '{"criteria":[]}'
        now = utc_now()
        session.add(
            ResearchClaimModel(
                id="old-claim",
                run_id=run.id,
                ordinal=1,
                claim="A prior ledger claim",
                classification="inference",
                created_at=now,
            )
        )
        session.add(
            ResearchReportModel(
                id="old-report",
                run_id=run.id,
                executive_summary="Old report",
                findings_json="{}",
                conflicts_uncertainty="Unverified",
                conclusion="Old conclusion",
                report_markdown="Old report",
                citation_validation_json=None,
                evidence_revision=1,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        invalidate_derived_artifacts(session, run)
        session.commit()
        assert not ResearchClaimRepository(session).list_for_run(run.id)
        assert run.ledger_revision is None
        versions = list(session.scalars(select(ResearchArtifactVersionModel)))
        assert {item.kind for item in versions} == {"ledger", "assessment", "report"}
        assert all(item.evidence_revision == 1 for item in versions)
    storage.close()

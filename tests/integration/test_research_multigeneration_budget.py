from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_core.knowledge.vector_index import VectorPoint, VectorSearchHit
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.retrieval.service import physical_embedding_request_bound
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    DocumentModel,
    ModelProfileModel,
    ModelProviderModel,
    ResearchModelCallAttemptModel,
    utc_now,
)
from sqlalchemy import select
from test_research_retrieval_worker import _seed


def _add_generations(storage: StorageRuntime, *, count: int = 3) -> None:
    now = utc_now()
    with storage.session() as session:
        document = session.get(DocumentModel, "document-a")
        assert document is not None
        template = {
            column.name: getattr(document, column.name)
            for column in DocumentModel.__table__.columns
        }
        for index in range(count):
            session.add(
                ModelProfileModel(
                    id=f"embedding-{index}",
                    provider_id="provider-a",
                    model_key=f"embedding-{index}",
                    can_embed=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.flush()
            if index == 0:
                target_document = document
            else:
                values = {
                    **template,
                    "id": f"generation-{index}",
                    "content_hash": str(index) * 64,
                    "chunk_count": 0,
                }
                target_document = DocumentModel(**values)
                session.add(target_document)
            target_document.embedding_model_id = f"embedding-{index}"
            target_document.qdrant_collection = f"collection-{index}"
            target_document.embedding_dimensions = 2
            target_document.updated_at = now - timedelta(seconds=index)
        session.commit()


class _EmptyVectorIndex:
    async def ready(self) -> bool:
        return True

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        pass

    async def upsert(self, name: str, points: list[VectorPoint]) -> None:
        pass

    async def delete_document(self, name: str, document_id: str) -> None:
        pass

    async def search(
        self,
        name: str,
        vector: list[float],
        *,
        workspace_id: str,
        limit: int,
    ) -> list[VectorSearchHit]:
        return []


@pytest.mark.parametrize(("retries", "expected"), [(0, 3), (2, 9)])
def test_physical_bound_counts_three_recent_targets_and_provider_retries(
    tmp_path: Path, retries: int, expected: int
) -> None:
    storage = StorageRuntime(tmp_path / "bound.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            assert physical_embedding_request_bound(session, "workspace-a") == 1
        _add_generations(storage, count=4)
        with storage.session() as session:
            provider = session.get(ModelProviderModel, "provider-a")
            assert provider is not None
            provider.max_retries = retries
            session.commit()
            assert physical_embedding_request_bound(session, "workspace-a") == expected
    finally:
        storage.close()


def test_processor_three_generations_and_empty_retries_preserve_report_budget(
    tmp_path: Path,
) -> None:
    """Exercise actual product/gateway/budget code with scripted HTTP, not model quality."""

    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "multigeneration.db")
        storage.initialize()
        _seed(storage)
        _add_generations(storage)
        calls: Counter[str] = Counter()

        def response(content: str) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
                },
            )

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            if request.url.path.endswith("/embeddings"):
                calls["embedding"] += 1
                return httpx.Response(
                    200,
                    json={
                        "data": [{"index": 0, "embedding": [0.25, 0.75]}],
                        "usage": {"prompt_tokens": 2, "total_tokens": 2},
                    },
                )
            prompt = body["messages"][0]["content"]
            user = body["messages"][-1]["content"]
            stage = next(
                name
                for name in [
                    "research_scope",
                    "research_decomposition",
                    "research_evidence_ledger",
                    "research_evidence_assessment",
                    "research_report_synthesis",
                    "research_report_semantic_review",
                ]
                if name in prompt
            )
            calls[stage] += 1
            if calls[stage] % 2:
                return response("")
            output: dict[str, Any]
            if stage == "research_scope":
                output = {
                    "goal": "Explain checkpoint durability",
                    "constraints": [],
                    "success_criteria": ["Explain completed-work durability"],
                    "given_facts": ["Only workspace notes are available"],
                    "assumptions": [],
                    "unknowns": [],
                }
            elif stage == "research_decomposition":
                output = {
                    "sub_questions": [
                        {
                            "question": question,
                            "purpose": "Find durability mechanism",
                            "retrieval_query": query,
                            "criterion_ids": ["C01"],
                            "expected_output": "Mechanism and limitations",
                        }
                        for question, query in [
                            (
                                "Explain durable checkpoint persistence.",
                                "durable checkpoint persistence",
                            ),
                            (
                                "Explain checkpoint work after restart.",
                                "checkpoint completed work restart",
                            ),
                        ]
                    ]
                }
            elif stage == "research_evidence_ledger":
                evidence_id = re.findall(r'"evidence_id":"([^"]+)"', user)[0]
                output = {
                    "claims": [
                        {
                            "claim": "Durable checkpoints preserve completed work.",
                            "classification": "evidence_backed",
                            "supporting_evidence_ids": [evidence_id],
                            "conflicting_evidence_ids": [],
                        }
                    ]
                }
            elif stage == "research_evidence_assessment":
                assert "scope.given_facts" in user
                assert "complete and executable" in user
                assert "local experiments that have not been run" in user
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
                            "status": "sufficient",
                            "claim_ids": [claim["claim_id"]],
                            "reason": "Mechanism has a source",
                        }
                    ],
                    "support_checks": [
                        {
                            "claim_id": claim["claim_id"],
                            "status": "supported",
                            "evidence_id": evidence_id,
                            "supporting_quote": excerpt,
                            "reason": "Exact source statement",
                        }
                    ],
                    "gap_queries": [],
                }
            elif stage == "research_report_synthesis":
                claims = json.loads(user.split("Validated claim ledger JSON:\n")[-1])
                ids = [item["claim_id"] for item in claims]
                output = {
                    "executive_summary": "Checkpoints preserve completed work.",
                    "executive_summary_claim_ids": ids,
                    "findings": [
                        {"title": "Durability", "synthesis": claims[0]["claim"], "claim_ids": ids}
                    ],
                    "conflicts_uncertainty": "No measured restart latency is available.",
                    "conflicts_uncertainty_claim_ids": [],
                    "conclusion": "Use persistent checkpoints.",
                    "conclusion_claim_ids": ids,
                }
            else:
                data = json.loads(user.split("\n")[-1])
                first_review = calls[stage] == 2
                output = {
                    "status": "unsupported" if first_review else "supported",
                    "issues": ["Narrow the conclusion"] if first_review else [],
                    "revised_report": data["report"] if first_review else None,
                }
            return response(json.dumps(output))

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
                        document_ids=["document-a"],
                    )
                )
                .id
            )
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=_EmptyVectorIndex(),
            checkpoint_path=tmp_path / "checkpoints.db",
        )
        try:
            await processor.start()
            for _ in range(12):
                if not await processor.run_once(worker_id="multigeneration-test"):
                    break
            with storage.session() as session:
                detail = ResearchService(session).get_detail(run_id)
                assert detail.run.status == "completed", (detail.run.stop_reason, calls)
                assert detail.report is not None
                assert detail.run.retrieval_query_count == 3
                assert detail.run.supplemental_query_count == 0
                assert len(detail.sub_questions) == 2
                policies = [
                    json.loads(item.retrieval_trace_json or "{}")["request_policy"]
                    for item in detail.sub_questions
                ]
                assert [item["query_allowance"] for item in policies] == [1, 2]
                assert all(item["query_request_cost"] == 3 for item in policies)
                assessment = json.loads(detail.run.assessment_json or "{}")
                assert assessment["query_request_cost"] == 3
                assert assessment["supplemental_request_allowance"] == 0
                attempts = list(session.scalars(select(ResearchModelCallAttemptModel)))
                assert len(attempts) == sum(calls.values()) == 23
                assert calls["embedding"] == 9
                assert calls["research_report_semantic_review"] == 4
                assert detail.claims[0].classification == "evidence_backed"
                assert all(attempt.status == "settled_unpriced" for attempt in attempts)
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

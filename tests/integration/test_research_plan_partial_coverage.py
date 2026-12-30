from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import pytest
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ResearchRunModel
from test_research_retrieval_worker import _seed


def _task(index: int, criterion_ids: list[str]) -> dict[str, Any]:
    return {
        "question": f"What checkpoint mechanism supports evidence need {index}?",
        "purpose": f"Retrieve distinct checkpoint evidence {index}",
        "retrieval_query": f"durable checkpoint persistence mechanism {index}",
        "criterion_ids": criterion_ids,
        "expected_output": f"Evidence and limitations for task {index}",
    }


def _runtime(
    criteria: list[str], tasks: list[dict[str, Any]], calls: Counter[str]
) -> ModelGatewayRuntime:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompt = body["messages"][0]["content"]
        user = body["messages"][-1]["content"]
        output: dict[str, Any]
        if "research_scope" in prompt:
            calls["scope"] += 1
            output = {
                "goal": "Evaluate durable checkpoint mechanisms and an actionable trial plan",
                "constraints": [],
                "success_criteria": criteria,
            }
        elif "research_decomposition" in prompt:
            calls["decompose"] += 1
            output = {"sub_questions": tasks}
        elif "research_evidence_ledger" in prompt:
            calls["ledger"] += 1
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
        elif "research_evidence_assessment" in prompt:
            calls["assessment"] += 1
            data = json.loads(user.split("\n")[-1])
            claim = data["claims"][0]
            evidence_id = claim["supporting_evidence_ids"][0]
            excerpt = next(
                item["text"] for item in data["evidence"] if item["evidence_id"] == evidence_id
            )
            assert len(data["criteria"]) == len(criteria)
            output = {
                "criteria": [
                    {
                        "criterion_id": item["criterion_id"],
                        "status": "sufficient" if item["criterion_id"] == "C02" else "insufficient",
                        "claim_ids": [claim["claim_id"]] if item["criterion_id"] == "C02" else [],
                        "reason": "Mechanism has an exact source"
                        if item["criterion_id"] == "C02"
                        else "Requested engineering decision or validation plan is still missing",
                    }
                    for item in data["criteria"]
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
        elif "research_report_synthesis" in prompt:
            calls["synthesis"] += 1
            claims = json.loads(user.split("Validated claim ledger JSON:\n")[-1])
            ids = [item["claim_id"] for item in claims]
            output = {
                "executive_summary": (
                    "Checkpoint evidence is available; the trial plan is incomplete."
                ),
                "executive_summary_claim_ids": ids,
                "findings": [
                    {"title": "Durability", "synthesis": claims[0]["claim"], "claim_ids": ids}
                ],
                "conflicts_uncertainty": "No executable engineering decision has been delivered.",
                "conflicts_uncertainty_claim_ids": [],
                "conclusion": "Complete the missing trial plan before adoption.",
                "conclusion_claim_ids": ids,
            }
        else:
            assert "research_report_semantic_review" in prompt
            calls["report_review"] += 1
            output = {"status": "supported", "issues": [], "revised_report": None}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(output)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    return ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _create_run(storage: StorageRuntime) -> str:
    with storage.session() as session:
        return (
            ResearchService(session)
            .create_run(
                ResearchRunCreate(
                    workspace_id="workspace-a",
                    conversation_id="conversation-a",
                    query="Research durable checkpoints and deliver an actionable trial decision.",
                    generation_model_id="structured-model",
                    contract_version=2,
                )
            )
            .id
        )


def test_real_graph_preserves_four_tasks_and_one_missing_goal_through_resume_and_review(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "partial-plan.db")
        storage.initialize()
        _seed(storage)
        criteria = [
            "Give a conditional adoption decision and an executable trial plan.",
            "Explain checkpoint mechanisms.",
            "Explain restart limitations.",
            "Compare source assumptions.",
            "Define measurement boundaries.",
            "Define data isolation.",
            "State untested results and uncertainty.",
        ]
        tasks = [
            _task(1, ["C02", "C02", "C99"]),
            _task(2, ["C03"]),
            _task(3, ["C04", "C05"]),
            _task(4, ["C06", "C07"]),
        ]
        calls: Counter[str] = Counter()
        runtime = _runtime(criteria, tasks, calls)
        run_id = _create_run(storage)
        checkpoint = tmp_path / "checkpoints.db"
        processor = ResearchProcessor(
            storage=storage, model_runtime=runtime, vector_index=None, checkpoint_path=checkpoint
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="partial-plan-test")
            assert calls == {"scope": 1, "decompose": 1}
            with storage.session() as session:
                detail = ResearchService(session).get_detail(run_id)
                assert detail.run.current_step == "planning.ready"
                assert detail.run.quality_status == "not_assessed"
                assert detail.run.assessment_json is None
                assert len(detail.sub_questions) == 5
                ids = [item.id for item in detail.sub_questions]
                for saved, original in zip(detail.sub_questions[:4], tasks, strict=True):
                    assert saved.question == original["question"]
                    assert saved.retrieval_query == original["retrieval_query"]
                    assert saved.purpose == original["purpose"]
                    assert saved.outcome_status == "pending"
                    assert saved.status == "pending"
                assert json.loads(detail.sub_questions[0].criterion_ids_json) == ["C02"]
                supplement = detail.sub_questions[-1]
                assert json.loads(supplement.criterion_ids_json) == ["C01"]
                for value in [supplement.question, supplement.purpose, supplement.retrieval_query]:
                    assert criteria[0] in (value or "")
                assert supplement.question != detail.run.query
                state = json.loads(supplement.task_result_json or "{}")
                assert state["planning_mapping"] == "fallback_unverified"
                assert state["criterion_verification"] == "not_assessed"
                step = next(item for item in detail.steps if item.step_key == "decompose")
                mapping = json.loads(step.metadata_json or "{}")["criterion_mapping"]
                assert mapping["unmapped_criterion_ids"] == []
                assert mapping["fallback_criterion_ids"] == ["C01"]
                assert mapping["invalid_criterion_ids_by_task"] == {"1": ["C99"]}

            # Reconstruct the actual worker/graph against its persisted checkpoint.
            await processor.close()
            processor = ResearchProcessor(
                storage=storage,
                model_runtime=runtime,
                vector_index=None,
                checkpoint_path=checkpoint,
            )
            await processor.start()
            for _ in range(10):
                if not await processor.run_once(worker_id="partial-plan-test"):
                    break
            with storage.session() as session:
                detail = ResearchService(session).get_detail(run_id)
                assert detail.run.status == "completed"
                assert detail.run.quality_status == "partial"
                assert detail.report is not None
                assert [item.id for item in detail.sub_questions] == ids
                assert calls["scope"] == calls["decompose"] == 1
                assert calls["assessment"] == 1
                assessment = json.loads(detail.run.assessment_json or "{}")
                missing_goal = next(
                    item for item in assessment["criteria"] if item["criterion_id"] == "C01"
                )
                assert missing_goal["status"] == "insufficient"
                assert detail.sub_questions[-1].outcome_status == "insufficient"
                assert (
                    "C01: insufficient - Requested engineering decision or validation plan "
                    "is still missing"
                ) in detail.report.report_markdown
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                limits = json.loads(run.budget_state_json or "{}")["limits"]
                assert limits["max_requests"] == 24
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["eight_tasks", "oversized_criterion"])
def test_real_graph_keeps_unmapped_work_when_task_or_text_limit_prevents_full_mapping(
    tmp_path: Path, case: str
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "bounded-plan.db")
        storage.initialize()
        _seed(storage)
        if case == "eight_tasks":
            criteria = [f"Required deliverable {index}" for index in range(1, 10)]
            tasks = [_task(1, ["C99"])] + [
                _task(index, [f"C{index + 1:02}"]) for index in range(2, 9)
            ]
            expected_unmapped = ["C01", "C02"]
            expected_count = 8
        else:
            criteria = [
                "A complete unshortened requirement " + "x" * 2200,
                "A short decision",
                "Fact",
            ]
            tasks = [_task(1, ["C03"])]
            expected_unmapped = ["C01"]
            expected_count = 2
        calls: Counter[str] = Counter()
        runtime = _runtime(criteria, tasks, calls)
        run_id = _create_run(storage)
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "bounded-checkpoints.db",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="bounded-plan-test")
            with storage.session() as session:
                detail = ResearchService(session).get_detail(run_id)
                assert len(detail.sub_questions) == expected_count
                assert detail.run.assessment_json is None
                assert detail.run.quality_status == "not_assessed"
                assert detail.sub_questions[0].question == tasks[0]["question"]
                step = next(item for item in detail.steps if item.step_key == "decompose")
                metadata = json.loads(step.metadata_json or "{}")
                assert metadata["reason"] == "PLAN_CRITERIA_UNMAPPED"
                assert metadata["criterion_mapping"]["unmapped_criterion_ids"] == expected_unmapped
                assert metadata["criterion_mapping"]["verification_status"] == "not_assessed"
                if case == "eight_tasks":
                    assert json.loads(detail.sub_questions[0].criterion_ids_json) == []
                    assert (
                        json.loads(detail.sub_questions[0].task_result_json or "{}")[
                            "planning_mapping"
                        ]
                        == "unmapped"
                    )
                    assert metadata["criterion_mapping"]["fallback_criterion_ids"] == []
                else:
                    supplement = detail.sub_questions[-1]
                    assert json.loads(supplement.criterion_ids_json) == ["C02"]
                    assert criteria[1] in (supplement.retrieval_query or "")
                    assert "C01" not in (supplement.retrieval_query or "")
                    assert len(supplement.retrieval_query or "") <= 2000
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())

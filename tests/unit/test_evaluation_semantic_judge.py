from __future__ import annotations

import asyncio
from pathlib import Path

from nexus_core.evaluation.adapters import EvaluationAdapterContext, SemanticJudgeAdapter
from nexus_core.evaluation.judge import (
    SemanticJudgeEvaluation,
    SemanticJudgeRequest,
    SemanticJudgeResponse,
    build_semantic_judge_prompt,
)
from nexus_core.evaluation.schemas import EvalCaseBinding, EvalCaseDefinition
from nexus_core.storage import StorageRuntime


class FakeJudge:
    async def evaluate(self, request: SemanticJudgeRequest) -> SemanticJudgeEvaluation:
        assert request.evidence[0].evidence_id == "E1"
        return SemanticJudgeEvaluation(
            response=SemanticJudgeResponse(
                groundedness_score=0.92,
                answer_relevance_score=0.90,
                research_semantic_quality_score=0.88,
                semantic_overreach=False,
                evidence_refs=["E1"],
                reason="The answer stays within the supplied evidence.",
            ),
            model_id="judge-test",
            prompt_version="semantic-judge-v1",
            prompt_hash="a" * 64,
        )


def test_semantic_judge_adapter_emits_versioned_quality_metrics(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db.sqlite3")
    storage.initialize()
    try:
        case = EvalCaseDefinition(
            case_id="semantic",
            subject="research",
            adapter="semantic_judge",
            input={"mode": "research_overreach"},
            expected={
                "min_groundedness": 0.85,
                "min_answer_relevance": 0.80,
                "min_research_semantic_quality": 0.85,
                "forbid_semantic_overreach": True,
            },
        )
        binding = EvalCaseBinding(
            payload={
                "question": "What does the evidence support?",
                "answer": "The selected evidence supports claim A.",
                "evidence": [{"evidence_id": "E1", "text": "Claim A is supported."}],
            }
        )
        result = asyncio.run(
            SemanticJudgeAdapter().execute(
                case,
                binding,
                EvaluationAdapterContext(
                    storage=storage,
                    repository_root=tmp_path,
                    semantic_judge=FakeJudge(),
                ),
            )
        )
        values = {metric.key: metric.value for metric in result.metrics}
        assert result.passed
        assert values["groundedness"] == 0.92
        assert values["answer_relevance"] == 0.90
        assert values["research_semantic_quality"] == 0.88
        assert values["semantic_overreach_rate"] == 0.0
        assert result.output["prompt_version"] == "semantic-judge-v1"
    finally:
        storage.close()


def test_semantic_judge_prompt_forbids_outside_knowledge() -> None:
    prompt = build_semantic_judge_prompt(
        SemanticJudgeRequest(
            question="Q",
            answer="A",
            evidence=[{"evidence_id": "E1", "text": "Evidence"}],
            mode="answer",
        )
    )
    assert "Do not use outside knowledge" in prompt
    assert "semantic_overreach=true" in prompt
    assert "[E1]" in prompt

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.model_gateway.service import ModelService
from nexus_core.storage import StorageRuntime

SEMANTIC_JUDGE_PROMPT_VERSION = "semantic-judge-v1"


class SemanticEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=12000)


class SemanticJudgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=8000)
    answer: str = Field(min_length=1, max_length=24000)
    evidence: list[SemanticEvidence] = Field(min_length=1, max_length=40)
    mode: str = Field(default="answer", max_length=80)


class SemanticJudgeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    groundedness_score: float = Field(ge=0.0, le=1.0)
    answer_relevance_score: float = Field(ge=0.0, le=1.0)
    research_semantic_quality_score: float = Field(ge=0.0, le=1.0)
    semantic_overreach: bool
    unsupported_claims: list[str] = Field(default_factory=list, max_length=20)
    evidence_refs: list[str] = Field(default_factory=list, max_length=40)
    reason: str = Field(min_length=1, max_length=1200)


@dataclass(frozen=True, slots=True)
class SemanticJudgeEvaluation:
    response: SemanticJudgeResponse
    model_id: str
    prompt_version: str
    prompt_hash: str


class SemanticJudge(Protocol):
    async def evaluate(self, request: SemanticJudgeRequest) -> SemanticJudgeEvaluation: ...


class ModelGatewaySemanticJudge:
    """Versioned semantic judge that stays behind the existing ModelGateway boundary."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        model_id: str,
    ) -> None:
        self.storage = storage
        self.model_runtime = model_runtime
        self.model_id = model_id

    async def evaluate(self, request: SemanticJudgeRequest) -> SemanticJudgeEvaluation:
        prompt = build_semantic_judge_prompt(request)
        with self.storage.session() as session:
            result = await ModelService(session, self.model_runtime).generate_structured(
                model_id=self.model_id,
                input_text=prompt,
                response_model=SemanticJudgeResponse,
                temperature=0.0,
                schema_name=SEMANTIC_JUDGE_PROMPT_VERSION,
            )
        return SemanticJudgeEvaluation(
            response=result.output,
            model_id=self.model_id,
            prompt_version=SEMANTIC_JUDGE_PROMPT_VERSION,
            prompt_hash=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        )


def build_semantic_judge_prompt(request: SemanticJudgeRequest) -> str:
    evidence_block = "\n\n".join(f"[{item.evidence_id}]\n{item.text}" for item in request.evidence)
    return (
        "You are the Nexus-Brain evaluation judge. Evaluate only from the supplied evidence. "
        "Do not use outside knowledge. Scores are numbers from 0.0 to 1.0. "
        "Groundedness measures whether answer claims are supported by evidence. "
        "Answer relevance measures whether the answer addresses the question. "
        "Research semantic quality measures whether the answer preserves evidence scope, "
        "uncertainty and conflicts without exaggeration. Set semantic_overreach=true when the "
        "answer makes a materially stronger, broader or more certain claim than the evidence. "
        "Keep reason concise and cite evidence IDs in evidence_refs.\n\n"
        f"Mode: {request.mode}\n"
        f"Question:\n{request.question}\n\n"
        f"Answer:\n{request.answer}\n\n"
        f"Evidence:\n{evidence_block}"
    )

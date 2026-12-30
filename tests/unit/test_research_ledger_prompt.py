from __future__ import annotations

import pytest
from nexus_core.research.prompts import build_evidence_ledger_prompt
from nexus_core.research.schemas import MAX_RESEARCH_CLAIMS, ResearchLedgerOutput
from pydantic import ValidationError


def test_ledger_prompt_is_bounded_and_avoids_absence_overclaim() -> None:
    prompt = build_evidence_ledger_prompt(
        query="Research the workspace evidence.",
        sub_questions=[
            {
                "ordinal": 1,
                "question": "What evidence exists?",
                "purpose": "Find evidence.",
            }
        ],
        evidence=[
            {
                "evidence_id": "evidence-a",
                "document_title": "Document",
                "chunk_id": "chunk-a",
                "page": None,
                "element_id": None,
                "excerpt": "Evidence text.",
            }
        ],
    )

    assert "usually 1 to 4 for a narrow" in prompt
    assert "never exceed 10 claims" in prompt
    assert "not every sentence, formula, or minor detail" in prompt
    assert "do not infer that a fact is absent" in prompt
    assert "clearly phrased as an inference" in prompt
    assert "background/related work" in prompt
    assert "Read adjacent context evidence" in prompt
    assert "excerpt_truncated" in prompt
    assert "context_complete is false" in prompt
    assert "citation metadata, not standalone research claims" in prompt


def test_research_ledger_schema_hard_limits_claim_count_to_ten() -> None:
    assert MAX_RESEARCH_CLAIMS == 10
    payload = {
        "claims": [
            {
                "claim": f"Claim {index}",
                "classification": "inference",
                "supporting_evidence_ids": [],
                "conflicting_evidence_ids": [],
            }
            for index in range(1, MAX_RESEARCH_CLAIMS + 1)
        ]
    }
    output = ResearchLedgerOutput.model_validate(payload)
    assert len(output.claims) == 10

    payload["claims"].append(
        {
            "claim": "Claim 11",
            "classification": "inference",
            "supporting_evidence_ids": [],
            "conflicting_evidence_ids": [],
        }
    )
    with pytest.raises(ValidationError):
        ResearchLedgerOutput.model_validate(payload)

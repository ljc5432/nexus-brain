from __future__ import annotations

from nexus_core.research.prompts import build_research_synthesis_prompt


def test_synthesis_prompt_keeps_claim_ledger_as_only_factual_input() -> None:
    prompt = build_research_synthesis_prompt(
        query="Research durable execution.",
        scope_json='{"goal":"Durability"}',
        claims=[
            {
                "claim_id": "claim-a",
                "ordinal": 1,
                "classification": "evidence_backed",
                "claim": "Checkpoint persistence preserves completed work.",
                "supporting_evidence_ids": ["evidence-a"],
                "conflicting_evidence_ids": [],
            }
        ],
    )

    assert "claim ledger is the only factual input" in prompt
    assert "Do not use personal memory, thread summaries, general model knowledge" in prompt
    assert "Do not emit citation markers such as [S1]" in prompt
    assert "Reference claims only by exact claim_id values" in prompt
    assert "Every evidence-backed claim must appear in at least one finding" in prompt
    assert "Every insufficient-evidence claim" in prompt
    assert "finding or in conflicts_uncertainty_claim_ids" in prompt
    assert "same claim may support more than one finding" in prompt
    assert "use an empty findings list" in prompt

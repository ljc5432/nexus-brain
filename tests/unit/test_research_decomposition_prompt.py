from __future__ import annotations

from nexus_core.research.prompts import build_decomposition_prompt
from nexus_core.research.schemas import ResearchScopeOutput


def test_decomposition_prompt_defines_retrieval_task_and_evidence_diversity_contract() -> None:
    scope = ResearchScopeOutput(
        goal="Understand the workspace document.",
        constraints=["Workspace evidence only."],
        success_criteria=["Cover distinct evidence needs."],
    )

    prompt = build_decomposition_prompt("Research the document.", scope)

    assert "retrieval task, not an anticipated report section" in prompt
    assert "one distinct evidence need" in prompt
    assert "expected retrieval overlap" in prompt
    assert "do not assume the contents of a named document before retrieval" in prompt
    assert "do not merge genuinely distinct evidence needs" in prompt
    assert "Use up to 6" in prompt
    assert "produce retrieval_query" in prompt
    assert "actual search input for the retrieval engine" in prompt
    assert "do not repeat its title in retrieval_query" in prompt
    assert "provide quotes" in prompt

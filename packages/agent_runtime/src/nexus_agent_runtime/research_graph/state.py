from __future__ import annotations

from typing import TypedDict


class ResearchState(TypedDict, total=False):
    """Small checkpoint-safe state shared by future ResearchGraph nodes.

    Workspace document bodies, prompts, and full reports are intentionally excluded. Nodes persist
    business artifacts in SQLite and keep only stable identifiers in graph checkpoints.
    """

    run_id: str
    workspace_id: str
    conversation_id: str
    goal: str
    constraints: list[str]
    success_criteria: list[str]
    sub_question_ids: list[str]
    current_sub_question_id: str | None
    evidence_ids: list[str]
    claim_ids: list[str]
    report_id: str | None

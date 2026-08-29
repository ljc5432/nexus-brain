from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from nexus_agent_runtime.research_graph import (
    RESEARCH_GRAPH_RECURSION_DEPTH,
    ResearchCheckpointIdentity,
    checkpoint_config,
)
from nexus_core.errors import ApiError
from nexus_core.research.schemas import (
    MAX_RESEARCH_SUB_QUESTIONS,
    ResearchDecompositionOutput,
    ResearchReportDraftOutput,
    ResearchRunCreate,
    ResearchScopeOutput,
)
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    ModelProfileModel,
    ModelProviderModel,
    WorkspaceModel,
)
from pydantic import ValidationError


def _seed_research_contract(storage: StorageRuntime) -> None:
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
                WorkspaceModel(
                    id="workspace-b",
                    name="Workspace B",
                    name_key="workspace b",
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
                    title="Research A",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                ConversationModel(
                    id="conversation-b",
                    workspace_id="workspace-b",
                    title="Research B",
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
                ModelProfileModel(
                    id="plain-model",
                    provider_id="provider-a",
                    model_key="plain-model",
                    display_name="Plain Model",
                    can_generate=True,
                    can_stream=False,
                    can_embed=False,
                    can_tools=False,
                    can_structured_output=False,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.commit()


def test_scope_and_decomposition_contracts_are_bounded_and_strict() -> None:
    scope = ResearchScopeOutput(
        goal="Compare the architecture decisions.",
        constraints=["Use workspace evidence only."],
        success_criteria=["Each finding is grounded."],
    )
    assert scope.goal.startswith("Compare")

    payload = {
        "sub_questions": [
            {
                "question": f"Question {index}?",
                "purpose": "Collect evidence.",
                "retrieval_query": f"evidence need {index}",
            }
            for index in range(1, MAX_RESEARCH_SUB_QUESTIONS + 1)
        ]
    }
    decomposition = ResearchDecompositionOutput.model_validate(payload)
    assert len(decomposition.sub_questions) == MAX_RESEARCH_SUB_QUESTIONS

    payload["sub_questions"].append(
        {
            "question": "Too many?",
            "purpose": "Exceed the hard limit.",
            "retrieval_query": "extra evidence need",
        }
    )
    with pytest.raises(ValidationError):
        ResearchDecompositionOutput.model_validate(payload)

    with pytest.raises(ValidationError):
        ResearchScopeOutput.model_validate(
            {
                "goal": "Research",
                "constraints": [],
                "success_criteria": ["Done"],
                "recursive_depth": 2,
            }
        )


def test_decomposition_rejects_duplicate_questions() -> None:
    with pytest.raises(ValidationError):
        ResearchDecompositionOutput.model_validate(
            {
                "sub_questions": [
                    {
                        "question": "What changed?",
                        "purpose": "Find changes.",
                        "retrieval_query": "changed evidence",
                    },
                    {
                        "question": "  WHAT   CHANGED? ",
                        "purpose": "Duplicate.",
                        "retrieval_query": "duplicate evidence",
                    },
                ]
            }
        )


def test_decomposition_rejects_duplicate_retrieval_queries() -> None:
    with pytest.raises(ValidationError):
        ResearchDecompositionOutput.model_validate(
            {
                "sub_questions": [
                    {
                        "question": "What changed?",
                        "purpose": "Find changes.",
                        "retrieval_query": "durable checkpoint evidence",
                    },
                    {
                        "question": "What is durable?",
                        "purpose": "Find durability.",
                        "retrieval_query": "  DURABLE   CHECKPOINT EVIDENCE ",
                    },
                ]
            }
        )


def test_research_report_draft_contract_is_strict_and_bounded() -> None:
    draft = ResearchReportDraftOutput.model_validate(
        {
            "executive_summary": "Two validated findings answer the question.",
            "executive_summary_claim_ids": ["claim-a", "claim-b"],
            "findings": [
                {
                    "title": "Durability",
                    "synthesis": "Checkpoint persistence preserves completed work.",
                    "claim_ids": ["claim-a"],
                },
                {
                    "title": "Isolation",
                    "synthesis": "Workspace boundaries constrain retrieval evidence.",
                    "claim_ids": ["claim-b"],
                },
            ],
            "conflicts_uncertainty": "No material conflict is represented in the ledger.",
            "conflicts_uncertainty_claim_ids": [],
            "conclusion": "The validated design is durable and workspace isolated.",
            "conclusion_claim_ids": ["claim-a", "claim-b"],
        }
    )
    assert len(draft.findings) == 2

    with pytest.raises(ValidationError):
        ResearchReportDraftOutput.model_validate(
            {
                **draft.model_dump(),
                "executive_summary_claim_ids": ["claim-a", "claim-a"],
            }
        )


def test_research_service_creates_workspace_bound_pending_run(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_research_contract(storage)
        with storage.session() as session:
            service = ResearchService(session)
            created = service.create_run(
                ResearchRunCreate(
                    workspace_id="workspace-a",
                    conversation_id="conversation-a",
                    query="  Compare S7 and S8 architecture.  ",
                    generation_model_id="structured-model",
                )
            )
            assert created.workspace_id == "workspace-a"
            assert created.conversation_id == "conversation-a"
            assert created.query == "Compare S7 and S8 architecture."
            assert created.status == "pending"
            assert created.pause_requested is False
            assert created.cancel_requested is False
            assert created.report_requested is True
            assert created.synthesis_completed_at is None
            assert created.report_completed_at is None

            read_back = service.get_run(created.id, workspace_id="workspace-a")
            assert read_back.id == created.id
            with pytest.raises(ApiError) as hidden:
                service.get_run(created.id, workspace_id="workspace-b")
            assert hidden.value.code == "RESEARCH_RUN_NOT_FOUND"
    finally:
        storage.close()


def test_research_service_rejects_cross_workspace_conversation_and_plain_model(
    tmp_path: Path,
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_research_contract(storage)
        with storage.session() as session:
            service = ResearchService(session)
            with pytest.raises(ApiError) as cross_workspace:
                service.create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-b",
                        query="Cross workspace research",
                        generation_model_id="structured-model",
                    )
                )
            assert cross_workspace.value.code == "CONVERSATION_NOT_FOUND"

            with pytest.raises(ApiError) as unsupported:
                service.create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="Use a plain generation model",
                        generation_model_id="plain-model",
                    )
                )
            assert unsupported.value.code == "MODEL_STRUCTURED_OUTPUT_UNSUPPORTED"
    finally:
        storage.close()


def test_checkpoint_identity_is_stable_and_state_depth_is_one() -> None:
    identity = ResearchCheckpointIdentity(run_id="run-123")
    assert identity.thread_id == "research:run-123"
    assert checkpoint_config("run-123") == {"configurable": {"thread_id": "research:run-123"}}
    assert RESEARCH_GRAPH_RECURSION_DEPTH == 1

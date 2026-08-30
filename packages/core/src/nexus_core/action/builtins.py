from __future__ import annotations

from nexus_core.action.contracts import ToolContract
from nexus_core.action.registry import ToolRegistry
from nexus_core.action.schemas import (
    ArtifactCreateInput,
    ArtifactOutput,
    ArtifactWriteInput,
    TaskCreateInput,
    TaskOutput,
    TaskUpdateInput,
    ToolIdempotencyMode,
    ToolRisk,
    WorkspaceListInput,
    WorkspaceListOutput,
    WorkspaceReadInput,
    WorkspaceReadOutput,
    WorkspaceSearchInput,
    WorkspaceSearchOutput,
)
from nexus_core.action.tools import (
    ArtifactCreateTool,
    ArtifactWriteTool,
    TaskCreateTool,
    TaskUpdateTool,
    WorkspaceListTool,
    WorkspaceReadTool,
    WorkspaceSearchTool,
)

WORKSPACE_READ = "workspace:read"
ARTIFACT_WRITE = "artifact:write"
TASK_WRITE = "task:write"


def build_builtin_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolContract(
            name="workspace.list",
            description="List documents that belong to the currently bound workspace.",
            input_model=WorkspaceListInput,
            output_model=WorkspaceListOutput,
            risk=ToolRisk.READ,
            permissions=frozenset({WORKSPACE_READ}),
            timeout_seconds=10,
            idempotency=ToolIdempotencyMode.READ_ONLY,
            handler=WorkspaceListTool(),
        )
    )
    registry.register(
        ToolContract(
            name="workspace.read",
            description="Read bounded document chunks from the currently bound workspace.",
            input_model=WorkspaceReadInput,
            output_model=WorkspaceReadOutput,
            risk=ToolRisk.READ,
            permissions=frozenset({WORKSPACE_READ}),
            timeout_seconds=10,
            idempotency=ToolIdempotencyMode.READ_ONLY,
            handler=WorkspaceReadTool(),
        )
    )
    registry.register(
        ToolContract(
            name="workspace.search",
            description="Search the current workspace through the existing S5A RetrievalService.",
            input_model=WorkspaceSearchInput,
            output_model=WorkspaceSearchOutput,
            risk=ToolRisk.READ,
            permissions=frozenset({WORKSPACE_READ}),
            timeout_seconds=120,
            idempotency=ToolIdempotencyMode.READ_ONLY,
            handler=WorkspaceSearchTool(),
        )
    )
    registry.register(
        ToolContract(
            name="artifact.create",
            description="Create a Markdown or plain-text artifact inside the workspace sandbox.",
            input_model=ArtifactCreateInput,
            output_model=ArtifactOutput,
            risk=ToolRisk.WRITE,
            permissions=frozenset({ARTIFACT_WRITE}),
            timeout_seconds=15,
            idempotency=ToolIdempotencyMode.KEYED,
            handler=ArtifactCreateTool(),
        )
    )
    registry.register(
        ToolContract(
            name="artifact.write",
            description="Replace artifact content and persist a new artifact version.",
            input_model=ArtifactWriteInput,
            output_model=ArtifactOutput,
            risk=ToolRisk.WRITE,
            permissions=frozenset({ARTIFACT_WRITE}),
            timeout_seconds=15,
            idempotency=ToolIdempotencyMode.KEYED,
            handler=ArtifactWriteTool(),
        )
    )
    registry.register(
        ToolContract(
            name="task.create",
            description="Create a workspace-scoped task.",
            input_model=TaskCreateInput,
            output_model=TaskOutput,
            risk=ToolRisk.WRITE,
            permissions=frozenset({TASK_WRITE}),
            timeout_seconds=10,
            idempotency=ToolIdempotencyMode.KEYED,
            handler=TaskCreateTool(),
        )
    )
    registry.register(
        ToolContract(
            name="task.update",
            description="Update fields on an existing workspace-scoped task.",
            input_model=TaskUpdateInput,
            output_model=TaskOutput,
            risk=ToolRisk.WRITE,
            permissions=frozenset({TASK_WRITE}),
            timeout_seconds=10,
            idempotency=ToolIdempotencyMode.KEYED,
            handler=TaskUpdateTool(),
        )
    )
    return registry

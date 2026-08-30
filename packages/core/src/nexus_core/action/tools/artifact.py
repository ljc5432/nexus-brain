from __future__ import annotations

from pydantic import BaseModel

from nexus_core.action.contracts import ToolInvocationContext
from nexus_core.action.schemas import ArtifactCreateInput, ArtifactWriteInput
from nexus_core.action.services import ArtifactService


class ArtifactCreateTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        args = ArtifactCreateInput.model_validate(payload)
        return ArtifactService(context.session, context.app_paths).create(
            context.workspace_id,
            args,
            action_run_id=context.action_run_id,
            tool_call_id=context.tool_call_id,
        )


class ArtifactWriteTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        args = ArtifactWriteInput.model_validate(payload)
        return ArtifactService(context.session, context.app_paths).write(
            context.workspace_id,
            args,
            tool_call_id=context.tool_call_id,
        )

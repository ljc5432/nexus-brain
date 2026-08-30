from __future__ import annotations

from pydantic import BaseModel

from nexus_core.action.contracts import ToolInvocationContext
from nexus_core.action.schemas import TaskCreateInput, TaskUpdateInput
from nexus_core.action.services import TaskService


class TaskCreateTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        args = TaskCreateInput.model_validate(payload)
        return TaskService(context.session).create(
            context.workspace_id,
            args,
            action_run_id=context.action_run_id,
            tool_call_id=context.tool_call_id,
        )


class TaskUpdateTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        args = TaskUpdateInput.model_validate(payload)
        return TaskService(context.session).update(context.workspace_id, args)

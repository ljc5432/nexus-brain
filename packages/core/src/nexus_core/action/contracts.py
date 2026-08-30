from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel
from sqlalchemy.orm import Session

from nexus_core.action.schemas import (
    ToolIdempotencyMode,
    ToolRisk,
    WorkspaceSearchOutput,
)
from nexus_core.paths import AppPaths


class WorkspaceSearchBackend(Protocol):
    async def search(
        self,
        *,
        workspace_id: str,
        query: str,
        top_k: int,
    ) -> WorkspaceSearchOutput: ...


@dataclass(frozen=True, slots=True)
class ToolInvocationContext:
    session: Session
    workspace_id: str
    app_paths: AppPaths
    granted_permissions: frozenset[str]
    approval_granted: bool = False
    search_backend: WorkspaceSearchBackend | None = None
    action_run_id: str | None = None
    tool_call_id: str | None = None


class ToolHandler(Protocol):
    async def invoke(
        self,
        payload: BaseModel,
        context: ToolInvocationContext,
    ) -> BaseModel: ...


@dataclass(frozen=True, slots=True)
class ToolContract:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    risk: ToolRisk
    permissions: frozenset[str]
    timeout_seconds: int
    idempotency: ToolIdempotencyMode
    handler: ToolHandler
    source: str = "builtin"
    provider: str | None = None

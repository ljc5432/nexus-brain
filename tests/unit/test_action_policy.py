from __future__ import annotations

from pathlib import Path

from nexus_core.action import (
    ToolContract,
    ToolIdempotencyMode,
    ToolInvocationContext,
    ToolPolicyDecision,
    ToolPolicyEngine,
    ToolRisk,
)
from nexus_core.paths import AppPaths
from nexus_core.storage import StorageRuntime
from pydantic import BaseModel
from sqlalchemy.orm import Session


class EmptyModel(BaseModel):
    pass


class EmptyTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        del payload, context
        return EmptyModel()


def _contract(risk: ToolRisk, permission: str) -> ToolContract:
    return ToolContract(
        name=f"test.{risk.value}",
        description="Policy test tool.",
        input_model=EmptyModel,
        output_model=EmptyModel,
        risk=risk,
        permissions=frozenset({permission}),
        timeout_seconds=5,
        idempotency=ToolIdempotencyMode.READ_ONLY,
        handler=EmptyTool(),
    )


def _context(
    session: Session,
    paths: AppPaths,
    permissions: frozenset[str],
    *,
    approval_granted: bool = False,
) -> ToolInvocationContext:
    return ToolInvocationContext(
        session=session,
        workspace_id="workspace-a",
        app_paths=paths,
        granted_permissions=permissions,
        approval_granted=approval_granted,
    )


def test_policy_allows_reads_requires_approval_for_writes_and_denies_missing_permissions(
    tmp_path: Path,
) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        with storage.session() as session:
            paths = AppPaths.resolve(tmp_path / "appdata")
            policy = ToolPolicyEngine()

            read = policy.evaluate(
                _contract(ToolRisk.READ, "workspace:read"),
                _context(session, paths, frozenset({"workspace:read"})),
            )
            assert read.decision == ToolPolicyDecision.ALLOW

            write = policy.evaluate(
                _contract(ToolRisk.WRITE, "artifact:write"),
                _context(session, paths, frozenset({"artifact:write"})),
            )
            assert write.decision == ToolPolicyDecision.APPROVAL_REQUIRED

            approved = policy.evaluate(
                _contract(ToolRisk.WRITE, "artifact:write"),
                _context(
                    session,
                    paths,
                    frozenset({"artifact:write"}),
                    approval_granted=True,
                ),
            )
            assert approved.decision == ToolPolicyDecision.ALLOW

            denied = policy.evaluate(
                _contract(ToolRisk.EXTERNAL, "network:external"),
                _context(
                    session,
                    paths,
                    frozenset(),
                    approval_granted=True,
                ),
            )
            assert denied.decision == ToolPolicyDecision.DENY
            assert denied.missing_permissions == ["network:external"]
    finally:
        storage.close()

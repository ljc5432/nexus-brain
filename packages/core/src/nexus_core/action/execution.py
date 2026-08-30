from __future__ import annotations

import asyncio

from pydantic import BaseModel

from nexus_core.action.contracts import ToolInvocationContext
from nexus_core.action.policy import ToolPolicyEngine
from nexus_core.action.registry import ToolRegistry
from nexus_core.action.schemas import PolicyEvaluation, ToolPolicyDecision
from nexus_core.errors import ApiError


class ToolExecutionService:
    """Validate -> policy -> execute -> validate-output for registered tools only."""

    def __init__(self, registry: ToolRegistry, *, policy: ToolPolicyEngine | None = None) -> None:
        self.registry = registry
        self.policy = policy or ToolPolicyEngine()

    def prepare(
        self,
        tool_name: str,
        arguments: dict[str, object],
        context: ToolInvocationContext,
    ) -> tuple[BaseModel, PolicyEvaluation]:
        contract = self.registry.require(tool_name)
        payload = self.registry.validate_input(tool_name, arguments)
        decision = self.policy.evaluate(contract, context)
        return payload, decision

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, object],
        context: ToolInvocationContext,
    ) -> BaseModel:
        contract = self.registry.require(tool_name)
        payload = self.registry.validate_input(tool_name, arguments)
        decision = self.policy.evaluate(contract, context)
        if decision.decision == ToolPolicyDecision.DENY:
            raise ApiError(
                code="TOOL_POLICY_DENIED",
                message="Tool execution was denied by policy.",
                status_code=403,
                details={
                    "tool_name": tool_name,
                    "risk": contract.risk.value,
                    "matched_rule": decision.matched_rule,
                    "missing_permissions": decision.missing_permissions,
                },
            )
        if decision.decision == ToolPolicyDecision.APPROVAL_REQUIRED:
            raise ApiError(
                code="TOOL_APPROVAL_REQUIRED",
                message="Tool execution requires explicit human approval.",
                status_code=409,
                details={
                    "tool_name": tool_name,
                    "risk": contract.risk.value,
                    "matched_rule": decision.matched_rule,
                },
            )

        try:
            result = await asyncio.wait_for(
                contract.handler.invoke(payload, context),
                timeout=float(contract.timeout_seconds),
            )
        except TimeoutError as error:
            raise ApiError(
                code="TOOL_TIMEOUT",
                message="Tool execution exceeded its registered timeout.",
                status_code=504,
                details={"tool_name": tool_name, "retryable": True},
            ) from error
        return self.registry.validate_output(tool_name, result)

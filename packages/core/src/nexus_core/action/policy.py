from __future__ import annotations

from nexus_core.action.contracts import ToolContract, ToolInvocationContext
from nexus_core.action.schemas import PolicyEvaluation, ToolPolicyDecision, ToolRisk


class ToolPolicyEngine:
    """Deterministic execution-layer policy; model output cannot override these rules."""

    def evaluate(
        self,
        contract: ToolContract,
        context: ToolInvocationContext,
    ) -> PolicyEvaluation:
        missing = sorted(contract.permissions - context.granted_permissions)
        if missing:
            return PolicyEvaluation(
                decision=ToolPolicyDecision.DENY,
                reason=(
                    "The execution context does not grant every permission required by the tool."
                ),
                risk=contract.risk,
                matched_rule="permissions.missing",
                missing_permissions=missing,
            )

        if contract.risk == ToolRisk.READ:
            return PolicyEvaluation(
                decision=ToolPolicyDecision.ALLOW,
                reason="Read-only registered tools are allowed inside the bound workspace.",
                risk=contract.risk,
                matched_rule="risk.read.allow",
            )

        if context.approval_granted:
            return PolicyEvaluation(
                decision=ToolPolicyDecision.ALLOW,
                reason="A verified approval authorizes this non-read tool call.",
                risk=contract.risk,
                matched_rule=f"risk.{contract.risk.value}.approved",
            )

        return PolicyEvaluation(
            decision=ToolPolicyDecision.APPROVAL_REQUIRED,
            reason="Non-read tool execution requires explicit human approval.",
            risk=contract.risk,
            matched_rule=f"risk.{contract.risk.value}.approval_required",
        )

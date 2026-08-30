from __future__ import annotations

import json

from nexus_core.action.schemas import PersistedActionPlan, ToolDescriptorRead


def build_action_plan_prompt(goal: str, tools: list[ToolDescriptorRead]) -> str:
    return _build_prompt(goal=goal, tools=tools, previous_plan=None, reason=None)


def build_action_replan_prompt(
    goal: str,
    tools: list[ToolDescriptorRead],
    previous_plan: PersistedActionPlan,
    *,
    reason: str,
    completed_tool_summaries: list[dict[str, object]],
) -> str:
    return _build_prompt(
        goal=goal,
        tools=tools,
        previous_plan=previous_plan,
        reason=reason,
        completed_tool_summaries=completed_tool_summaries,
    )


def _build_prompt(
    *,
    goal: str,
    tools: list[ToolDescriptorRead],
    previous_plan: PersistedActionPlan | None,
    reason: str | None,
    completed_tool_summaries: list[dict[str, object]] | None = None,
) -> str:
    tool_payload = [
        {
            "name": tool.name,
            "description": tool.description,
            "risk": tool.risk.value,
            "permissions": tool.permissions,
            "input_schema": tool.input_schema,
        }
        for tool in tools
    ]
    contract = {
        "summary": "short description of the execution plan",
        "steps": [
            {
                "objective": "what this step accomplishes",
                "tool_name": "exact registered tool name",
                "arguments": {"exact": "arguments accepted by the tool input schema"},
                "reason": "why this tool is needed",
                "success_criteria": "observable condition proving the step succeeded",
            }
        ],
    }
    lines = [
        "You are the bounded ActionGraph planner for Nexus-Brain.",
        "Return exactly one JSON object and no prose outside JSON.",
        "Use only tools in REGISTERED_TOOLS. Never invent a tool, shell command, filesystem API,",
        "database write, network call, or hidden capability.",
        "A plan contains 1-8 ordered steps. Every step must contain executable arguments now;",
        (
            "do not use placeholders such as <id>, TBD, previous_result, or "
            "natural-language pseudo-JSON."
        ),
        "READ tools may execute automatically. WRITE/DESTRUCTIVE/EXTERNAL tools are allowed in",
        "the plan but the runtime will require deterministic policy checks and human approval.",
        "Do not try to bypass approval or encode a side effect inside a READ tool.",
        "Prefer the smallest plan that can satisfy the goal.",
        "JSON_SHAPE:",
        json.dumps(contract, ensure_ascii=False, separators=(",", ":")),
        "REGISTERED_TOOLS:",
        json.dumps(tool_payload, ensure_ascii=False, separators=(",", ":")),
        "GOAL:",
        goal,
    ]
    if previous_plan is not None:
        lines.extend(
            [
                "REPLAN_CONSTRAINTS:",
                "This is the single allowed replan. Do not repeat any completed side-effectful",
                "tool call with the same arguments. Produce only the remaining work needed.",
                "PREVIOUS_PLAN:",
                previous_plan.model_dump_json(),
                "REPLAN_REASON:",
                reason or "Execution could not continue.",
                "COMPLETED_TOOL_SUMMARIES:",
                json.dumps(
                    completed_tool_summaries or [], ensure_ascii=False, separators=(",", ":")
                ),
            ]
        )
    return "\n".join(lines)

# S9 Batch 3 — Product Closure Acceptance

Batch 3 closes the S9 development surface without adding a migration. Alembic head remains
`20260829_0013`.

## Delivered surface

- Thin Action API for run create/list/detail/cancel and approval resolve.
- Tool Registry API for UI/audit visibility.
- Action desktop UI with plan, ToolCall ledger, policy, Approve/Reject/Edit and diagnostics link.
- Transport-neutral MCP adapter that converts discovered MCP JSON schemas into Nexus Tool Contracts.
- MCP tools are always `EXTERNAL`, default to non-idempotent execution, require `mcp:invoke`, and use
  the same Registry → validation → Policy → Approval → execution path as built-ins.
- ActionProcessor/ActionGraphRuntime accept an injected shared registry so MCP contracts cannot be
  routed around the normal runtime.
- S6 Diagnostics run focus is shared by Research and Action runs.

## Deliberately out of scope for V1

- MCP marketplace/server management UI.
- Arbitrary shell/PowerShell tools.
- Automatic trust of MCP server risk annotations.
- Automatic retry of MCP external side effects.
- Separate Action trace UI.

## Automated checks

```powershell
python -m pytest `
  tests/integration/test_action_api.py `
  tests/integration/test_action_worker.py `
  tests/integration/test_action_mcp_worker.py `
  tests/security/test_action_mcp_policy.py `
  tests/security/test_action_sandbox.py `
  -vv
```

Then run the fixed repository gate:

```powershell
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
.\scripts\check.ps1
```

## Manual Desktop E2E before G9

1. Create a READ-only Action run and verify it can complete without approval.
2. Create an `artifact.create` or `task.create` Action run and verify it stops at
   `waiting_approval` with zero side effect before approval.
3. Approve and verify the same run resumes and produces exactly one side effect.
4. Repeat with Reject and Edit; Edit must be schema validated before execution.
5. Restart Desktop while waiting for approval, then approve and confirm checkpoint resume.
6. Cancel a running/waiting Action and confirm unfinished steps/tool calls/approvals terminate.
7. Switch Workspace and confirm foreign Action runs are invisible.
8. Open Diagnostics from Action and confirm correlated `action.*` events are shown.
9. Execute the MCP integration fixture and confirm an external MCP call cannot execute before
   approval and is never auto-retried.

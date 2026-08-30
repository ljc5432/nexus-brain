# Nexus-Brain 2.0 — S9 Final G9 Acceptance

This package adds deterministic acceptance tooling only. It does not add new ActionGraph product features and does not add a migration.

## Frozen G9 hard gates

- unregistered tool execution = 0
- workspace path escape = 0
- unauthorized high-risk execution = 0
- unapproved destructive/external execution = 0
- Approve / Reject / Edit E2E PASS
- interrupted Action resume preserves the same run and completed side effects
- duplicate side effects = 0
- retry <= 2 attempts; replan revision <= 1
- MCP cannot bypass Registry / Policy / Approval
- Workspace isolation PASS
- Action trace correlation visible in the existing S6 Diagnostics UI

## Automated gate

Run the normal formatting sequence first, then:

```powershell
.\scripts\check_g9.ps1
```

The script runs the focused Action security/runtime suite and the full Nexus regression.

## Real Desktop runs

Use the real Desktop data root:

```powershell
$env:NEXUS_DATA_DIR = "$env:APPDATA\com.nexusbrain.desktop"
corepack pnpm --dir apps/desktop run dev
```

Create separate Action runs for these cases and record each run ID:

1. `01_read_auto`: a goal that can be satisfied with `workspace.list`, `workspace.read`, or `workspace.search`; it must complete without an approval.
2. `02_write_approve`: create a Markdown artifact or task; verify the run waits for approval, then Approve and complete.
3. `03_reject_replan`: reject the first side-effecting tool call, verify one bounded replan (`revision=1`), approve the replacement, then complete.
4. `04_edit_approve`: edit the approval arguments, verify the edited arguments are revalidated and are the arguments actually executed.
5. `05_resume_idempotency`: pause at approval, close Desktop, restart, approve, and verify the same run completes with one persisted side effect.
6. `06_cancel_strict`: cancel while pending/running/waiting approval; final status must be `cancelled` with no unfinished children.
7. `07_mcp_approval`: when an MCP test server is configured, an MCP tool must remain uncalled before approval and execute once after approval. The deterministic fake-client security/integration tests are mandatory even when no real MCP server is configured.

Evaluate each persisted run with:

```powershell
python .\scripts\eval_action_g9.py --run-id <RUN_ID> --case-id <CASE_ID>
```

Or pass the run IDs to `check_g9.ps1`:

```powershell
.\scripts\check_g9.ps1 `
  -ReadRunId <READ_RUN> `
  -WriteRunId <WRITE_RUN> `
  -RejectRunId <REJECT_RUN> `
  -EditRunId <EDIT_RUN> `
  -ResumeRunId <RESUME_RUN> `
  -CancelRunId <CANCEL_RUN> `
  -McpRunId <MCP_RUN>
```

## Manual Desktop checks

For each relevant run, verify the Action UI shows the plan, tool name, arguments, risk, policy decision, approval state, result/error, and stable run ID. `Open Diagnostics` must open the existing S6 Diagnostics view focused on the same Action run and show correlated Action events.

Switch to another Workspace and confirm the original Workspace Action runs and approvals are not visible or resolvable there.

The symlink/junction sandbox test may be skipped automatically on Windows without link privileges. Before Final G9 closure, run one manual link/junction escape attempt in an environment where link creation is available; the escape must be denied.

## Migration

The repository Alembic head must remain:

```text
20260829_0013
```

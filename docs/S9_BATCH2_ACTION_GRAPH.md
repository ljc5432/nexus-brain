# S9 Batch 2 — Durable ActionGraph / HITL / Idempotency

Status target: **Batch 2 implementation complete; functional/G9 acceptance remains.**

This increment builds on migration `20260829_0013`; it intentionally adds **no new migration**.

## Frozen execution chain

`goal -> structured plan -> registered tool -> strict args -> deterministic policy -> approval (if required) -> execute -> deterministic verify -> persist/trace`

Safety rules:

- Structured planning is fail-closed. Invalid/empty planning has one bounded planner-level repair attempt; no tool call is created unless the final plan uses registered tools with valid arguments.
- READ tools may execute automatically. WRITE/DESTRUCTIVE/EXTERNAL tools require a persisted approval before execution.
- Approval supports approve / reject / edit. Edited arguments are schema-validated again and policy is evaluated again at execution time.
- Approval is a real LangGraph interrupt boundary. Resume uses the same `action:{run_id}` checkpoint and does not repeat the completed planning call.
- Tool calls persist `args_hash`, `idempotency_key`, status, attempts and result reference before/after side effects.
- Retry is bounded to two total tool attempts. A failed attempt budget remains exhausted after process restart.
- Replan is bounded to one revision. Replans cannot repeat an already completed non-read call with the same arguments.
- Committed artifact/task side effects can be recovered from the original ToolCall after a worker crash. Artifact create also adopts the narrow orphan-file crash window when the exact expected content is present inside the workspace sandbox.
- Result verification is deterministic and validates workspace provenance plus persisted artifact/task state.
- Cancellation wins over unfinished work and clears worker locks.
- No arbitrary shell/PowerShell or unregistered execution path is introduced.

## Worker integration

The desktop worker starts an `ActionProcessor` beside ingestion and Research. Checkpoints live at:

`<NEXUS_DATA_DIR>/runtime/action-checkpoints.sqlite3`

A waiting approval is not polled as executable work. Resolving approval requeues the same run and resumes its interrupt checkpoint.

## Batch 2 tests

Key new tests cover:

- fail-closed planner behavior for invented tools;
- persisted approval and approval edit;
- write execution after approval;
- crash-after-side-effect idempotency recovery;
- orphan artifact-create adoption;
- cancel propagation while waiting for approval;
- worker approval interrupt/resume without replanning;
- one bounded replan after rejection.

Final S9 G9 still requires Batch 3 API/UI/MCP integration and real Desktop approval/security E2E.

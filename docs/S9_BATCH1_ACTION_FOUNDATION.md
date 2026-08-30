# S9 Batch 1 — Action Tool Platform & Security Foundation

This batch implements the frozen `NB2-ACT-01` through `NB2-ACT-04` boundary without starting the
ActionGraph runtime yet.

## Included

- Tool Contract + authoritative Tool Registry.
- Deterministic risk/policy engine with `READ / WRITE / DESTRUCTIVE / EXTERNAL` and
  `ALLOW / APPROVAL_REQUIRED / DENY`.
- Execution service that validates arguments before policy, enforces registered timeouts, and
  validates tool output.
- Workspace artifact sandbox that denies traversal, absolute/drive/UNC paths, alternate data
  streams, and symlink escape.
- Built-in V1 tools:
  - `workspace.list`
  - `workspace.read`
  - `workspace.search` (adapter reuses S5A `RetrievalService`)
  - `artifact.create`
  - `artifact.write`
  - `task.create`
  - `task.update`
- Artifact and task persistence.
- S9 durable persistence contracts for upcoming ActionGraph runs, steps, tool calls, and approvals.
- Alembic revision `20260829_0013`.

## Deliberately deferred to Batch 2/3

- Model-driven ActionGraph planning/selection.
- Durable Action worker/checkpoint execution.
- HITL approval persistence workflows and UI.
- Idempotency replay/retry runtime logic.
- MCP adapter.
- Action HTTP API / desktop UI.

The important security invariant already applies in Batch 1: unregistered tools cannot execute,
workspace scope is supplied by trusted execution context rather than model arguments, and every
non-read built-in tool requires approval before execution.

from __future__ import annotations

from typing import TypedDict


class ActionState(TypedDict, total=False):
    """Checkpoint-safe ActionGraph state; business payloads stay in SQLite."""

    run_id: str
    workspace_id: str
    tool_call_id: str | None
    approval_id: str | None
    last_error_code: str | None
    result_ref: str | None

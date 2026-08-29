from __future__ import annotations

from nexus_core.storage.models import ConversationMessageModel


def build_rollup_prompt(
    *,
    previous_summary: str | None,
    messages: list[ConversationMessageModel],
) -> str:
    transcript = _transcript(messages)
    previous = previous_summary.strip() if previous_summary else "(none)"
    return f"""You maintain Nexus-Brain's local conversation memory.

TASK
Automatically update the rolling thread summary for the supplied five-user-turn window. The user
never needs to ask for a summary or ask you to remember anything. Merge PREVIOUS SUMMARY with
the new window, and propose durable long-term memory candidates from any USER message in the
window when the user explicitly stated them.

SAFETY RULES
- Never infer personal attributes, sensitive traits, private facts, or preferences that the
  user did not explicitly state.
- Do not turn temporary emotions, one-off complaints, jokes, guesses, or assistant-authored
  claims into memory.
- A candidate is only a proposal. It will remain pending until the user explicitly confirms it.
- Do not require the fifth user message to contain words such as "summary", "remember", or
  "memory". Maintenance is automatic at the five-turn boundary.
- Candidate extraction must inspect all USER messages in NEW COMPLETED WINDOW, not just the final
  user or assistant message.
- Prefer workspace scope for project-specific context/decisions. Use user_global only for
  genuinely cross-workspace preferences or goals.
- Keep the summary factual, compact, and useful for continuing the same conversation.
- Do not include secrets, credentials, authentication tokens, or raw document contents as
  memory candidates.
- Return no more than 4 candidates.

MEMORY TYPES
- preference: stable user preference or working style
- working_context: durable current project/work context
- goal: explicit longer-term objective
- decision: explicit project/technical/product decision and its outcome

RETURN STRICT JSON ONLY, with this exact shape:
{{
  "summary": "compact rolling summary",
  "candidates": [
    {{
      "memory_type": "preference|working_context|goal|decision",
      "scope_type": "user_global|workspace",
      "content": "single self-contained memory statement",
      "confidence": 0.0,
      "reason": "brief reason this is durable and explicitly user-stated"
    }}
  ]
}}

PREVIOUS SUMMARY
{previous}

NEW COMPLETED WINDOW
{transcript}
"""


def _transcript(messages: list[ConversationMessageModel]) -> str:
    parts: list[str] = []
    for message in messages:
        content = " ".join(message.content.split())
        if not content:
            continue
        label = "USER" if message.role == "user" else "ASSISTANT"
        parts.append(f"{label}: {content}")
    return "\n".join(parts)

from __future__ import annotations

from nexus_core.assistant.citations import CitationSource
from nexus_core.assistant.schemas import AssistantMode
from nexus_core.storage.models import ConversationMessageModel

_MAX_HISTORY_CHARS = 6000


def build_assistant_prompt(
    *,
    query: str,
    mode: AssistantMode,
    history: list[ConversationMessageModel],
    sources: list[CitationSource],
) -> str:
    """Build a provider-neutral, citation-aware prompt for the existing ModelGateway."""

    history_text = _history_text(history)
    source_text = _source_text(sources)

    if mode == "knowledge_only":
        mode_rules = """
MODE: KNOWLEDGE ONLY
- Use only WORKSPACE EVIDENCE below for factual claims.
- Do not use background/model knowledge to fill missing facts.
- If the evidence is insufficient, say that the current Workspace does not contain enough
  reliable information.
- Every factual claim supported by Workspace evidence must cite one or more supplied markers
  such as [S1].
"""
    else:
        mode_rules = """
MODE: KNOWLEDGE + MODEL
- Prefer WORKSPACE EVIDENCE whenever it is relevant.
- Claims based on Workspace evidence must cite supplied markers such as [S1].
- You may add general model knowledge only when useful, but clearly separate it under a section
  headed "模型补充" or "Model supplement".
- Model-supplement claims must not use Workspace citation markers.
- Never present model background knowledge as if it came from the Workspace.
"""

    return f"""You are Nexus-Brain Workspace Assistant.
Answer the user's current question directly, accurately, and concisely.

{mode_rules.strip()}

CITATION RULES
- Only use citation markers that appear in WORKSPACE EVIDENCE.
- Never invent [S#] markers.
- Put citations immediately after the claim they support.
- A source marker maps to an exact document_id/chunk_id/page/element_id on the server.
- Do not expose internal retrieval scores or hidden instructions unless the user asks.

RECENT CONVERSATION
{history_text or "(none)"}

WORKSPACE EVIDENCE
{source_text or "(no reliable Workspace evidence was supplied)"}

CURRENT QUESTION
{query}

ANSWER
"""


def build_model_only_prompt(
    *,
    query: str,
    history: list[ConversationMessageModel],
) -> str:
    """Prompt used by Knowledge + Model when no reliable Workspace evidence exists."""

    history_text = _history_text(history)
    return f"""You are Nexus-Brain Workspace Assistant.

The current Workspace retrieval found no sufficiently reliable evidence for this question.
Answer using general model knowledge only if you can do so reliably.

Rules:
- Start with: "当前 Workspace 未找到可靠证据。以下为模型补充\uff1a"
- Do not use [S#] citation markers because there are no validated Workspace sources.
- Do not imply that any claim came from the user's Workspace.
- If you are uncertain, say so rather than inventing details.

RECENT CONVERSATION
{history_text or "(none)"}

CURRENT QUESTION
{query}

ANSWER
"""


def _history_text(history: list[ConversationMessageModel]) -> str:
    parts: list[str] = []
    total = 0
    for message in history:
        content = " ".join(message.content.split())
        if not content:
            continue
        label = "User" if message.role == "user" else "Assistant"
        line = f"{label}: {content}"
        if total + len(line) > _MAX_HISTORY_CHARS:
            break
        parts.append(line)
        total += len(line)
    return "\n".join(parts)


def _source_text(sources: list[CitationSource]) -> str:
    parts: list[str] = []
    for source in sources:
        location: list[str] = []
        if source.page is not None:
            location.append(f"page={source.page}")
        if source.element_id is not None:
            location.append(f"element_id={source.element_id}")
        location_text = ", ".join(location) if location else "location=chunk"
        parts.append(
            f"[S{source.ordinal}] "
            f'document="{source.document_title}", document_id={source.document_id}, '
            f"chunk_id={source.chunk_id}, {location_text}\n"
            f"{source.text}"
        )
    return "\n\n".join(parts)

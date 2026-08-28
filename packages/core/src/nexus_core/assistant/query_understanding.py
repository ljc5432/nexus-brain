from __future__ import annotations

import re
from dataclasses import dataclass

_MAX_RETRIEVAL_QUERY_CHARS = 4000
_MAX_HISTORY_CONTEXT_CHARS = 800

_FOLLOW_UP_PATTERNS = (
    r"^(那|那么|这个|这个呢|它|它呢|上述|前面|继续|然后|为什么呢|怎么做|具体呢|还有呢)",
    r"(该方法|该模型|该框架|这个方法|这个模型|这个框架|上面提到|前面提到)",
    r"^(and|so|then|what about|how about|why|how|it|that|this|they)\b",
    r"\b(the above|the previous|that method|this model|this framework)\b",
)
_FOLLOW_UP_RE = re.compile("|".join(f"(?:{pattern})" for pattern in _FOLLOW_UP_PATTERNS), re.I)


@dataclass(frozen=True, slots=True)
class QueryUnderstanding:
    original_query: str
    retrieval_query: str
    used_history: bool
    reason: str


def rewrite_query(query: str, recent_user_messages: list[str]) -> QueryUnderstanding:
    """Conservative baseline query understanding.

    S5B intentionally avoids a second LLM call for query rewriting. Independent questions pass
    through unchanged. Short/deictic follow-ups are expanded with the latest user turn so retrieval
    has enough subject context without turning the assistant into a hidden agent graph.
    """

    normalized = " ".join(query.split())
    if not recent_user_messages:
        return QueryUnderstanding(normalized, normalized, False, "standalone-no-history")

    is_follow_up = bool(_FOLLOW_UP_RE.search(normalized)) or (
        len(normalized) <= 24 and normalized.endswith(("?", "\uff1f"))
    )
    if not is_follow_up:
        return QueryUnderstanding(normalized, normalized, False, "standalone")

    previous = " ".join(recent_user_messages[-1].split())
    previous = previous[-_MAX_HISTORY_CONTEXT_CHARS:]
    expanded = f"{previous}\nFollow-up: {normalized}"
    return QueryUnderstanding(
        normalized,
        expanded[:_MAX_RETRIEVAL_QUERY_CHARS],
        True,
        "follow-up-expanded-with-latest-user-turn",
    )

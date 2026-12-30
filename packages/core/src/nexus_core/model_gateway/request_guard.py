from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Protocol

import httpx

if TYPE_CHECKING:
    from nexus_core.model_gateway.gateway import ProviderTarget


class RequestGuard(Protocol):
    """Account for physical requests, including transport and structured-output retries."""

    def reserve(self, target: ProviderTarget, path: str, body: dict[str, Any]) -> str: ...

    def settle(self, attempt_id: str, response: httpx.Response) -> None: ...

    def mark_unknown(self, attempt_id: str) -> None: ...


_request_guard: ContextVar[RequestGuard | None] = ContextVar("model_request_guard", default=None)


def current_request_guard() -> RequestGuard | None:
    return _request_guard.get()


def is_request_guard_stop(code: str) -> bool:
    """Budget/control stops must never be hidden by an optional-stage fallback."""
    return code.startswith(("RESEARCH_BUDGET", "RESEARCH_USAGE")) or code in {
        "RESEARCH_CONTROL_REQUESTED",
        "RESEARCH_PRICE_REQUIRED",
        "RESEARCH_OUTPUT_LIMIT_REQUIRED",
    }


@contextmanager
def bind_request_guard(guard: RequestGuard) -> Iterator[None]:
    token = _request_guard.set(guard)
    try:
        yield
    finally:
        _request_guard.reset(token)

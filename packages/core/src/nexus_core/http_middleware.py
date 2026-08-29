from __future__ import annotations

import re
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexus_core.observability import record_event
from nexus_core.request_context import (
    bind_request_id,
    bind_trace_id,
    reset_request_id,
    reset_trace_id,
)

_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _safe_header_id(headers: Headers, name: str) -> str | None:
    incoming = headers.get(name)
    if incoming and _SAFE_REQUEST_ID.fullmatch(incoming):
        return incoming
    return None


def _request_id_from(scope: Scope) -> str:
    headers = Headers(scope=scope)
    return _safe_header_id(headers, "x-request-id") or uuid4().hex


def _trace_id_from(scope: Scope, request_id: str) -> str:
    headers = Headers(scope=scope)
    return _safe_header_id(headers, "x-nexus-trace-id") or request_id


class RequestContextMiddleware:
    """Pure ASGI request correlation and HTTP timing middleware shared by API and Worker."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id_from(scope)
        trace_id = _trace_id_from(scope, request_id)
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["trace_id"] = trace_id
        request_token = bind_request_id(request_id)
        trace_token = bind_trace_id(trace_id)
        started = perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Nexus-Trace-ID"] = trace_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = max(0, round((perf_counter() - started) * 1000))
            path = str(scope.get("path", ""))
            if not path.startswith("/health/"):
                record_event(
                    "http.request.completed",
                    component="http",
                    status="failed" if status_code >= 500 else "ok",
                    duration_ms=duration_ms,
                    metric="http.request",
                    attributes={
                        "method": str(scope.get("method", "")),
                        "path": path,
                        "status_code": status_code,
                    },
                )
            reset_trace_id(trace_token)
            reset_request_id(request_token)

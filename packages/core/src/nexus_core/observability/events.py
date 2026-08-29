from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Literal
from uuid import uuid4

EventStatus = Literal["ok", "failed", "degraded", "no_evidence"]

_logger = logging.getLogger("nexus.observability")


def record_event(
    event: str,
    *,
    component: str,
    status: str = "ok",
    duration_ms: int | None = None,
    metric: str | None = None,
    error_code: str | None = None,
    retryable: bool | None = None,
    workspace_id: str | None = None,
    document_id: str | None = None,
    job_id: str | None = None,
    conversation_id: str | None = None,
    message_id: str | None = None,
    operation_id: str | None = None,
    parent_span_id: str | None = None,
    attributes: Mapping[str, Any] | None = None,
    level: int | None = None,
) -> None:
    """Emit a redaction-aware structured observability event.

    Callers should pass identifiers, counters and timings only. User queries, prompts, document
    bodies and generated answers deliberately do not belong in operational telemetry.
    """

    resolved_level = level
    if resolved_level is None:
        resolved_level = logging.ERROR if status == "failed" else logging.INFO
    extra: dict[str, Any] = {
        "event": event,
        "component": component,
        "status": status,
        "span_id": uuid4().hex[:16],
    }
    optional = {
        "duration_ms": duration_ms,
        "metric": metric,
        "error_code": error_code,
        "retryable": retryable,
        "workspace_id": workspace_id,
        "document_id": document_id,
        "job_id": job_id,
        "conversation_id": conversation_id,
        "message_id": message_id,
        "operation_id": operation_id,
        "parent_span_id": parent_span_id,
    }
    extra.update({key: value for key, value in optional.items() if value is not None})
    if attributes:
        extra["attributes"] = dict(attributes)
    _logger.log(resolved_level, event, extra=extra)

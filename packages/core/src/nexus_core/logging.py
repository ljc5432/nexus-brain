from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, ClassVar

from nexus_core.request_context import (
    get_operation_id,
    get_request_id,
    get_run_id,
    get_trace_id,
)

_SECRET_KEY = re.compile(
    r"(api[_-]?key|authorization|token|secret|password|credential)",
    re.IGNORECASE,
)
_SECRET_TEXT_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*)([^\s,;]+)"),
)
_OBSERVABILITY_FIELDS = frozenset(
    {
        "service",
        "component",
        "event",
        "trace_id",
        "span_id",
        "parent_span_id",
        "operation_id",
        "workspace_id",
        "document_id",
        "job_id",
        "conversation_id",
        "message_id",
        "duration_ms",
        "status",
        "error_code",
        "retryable",
        "metric",
    }
)


def redact_text(value: str) -> str:
    redacted = value
    for pattern in _SECRET_TEXT_PATTERNS:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted


def sanitize(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): "[REDACTED]" if _SECRET_KEY.search(str(key)) else sanitize(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [sanitize(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, int | float | bool) or value is None:
        return value
    return repr(value)


class JsonFormatter(logging.Formatter):
    _standard_fields: ClassVar[frozenset[str]] = frozenset(
        {
            "name",
            "msg",
            "args",
            "levelname",
            "levelno",
            "pathname",
            "filename",
            "module",
            "exc_info",
            "exc_text",
            "stack_info",
            "lineno",
            "funcName",
            "created",
            "msecs",
            "relativeCreated",
            "thread",
            "threadName",
            "processName",
            "process",
            "taskName",
        }
    )

    def __init__(self, *, service: str | None = None) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        message = redact_text(record.getMessage())
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": getattr(record, "service", None) or self.service,
            "logger": record.name,
            "event": getattr(record, "event", None) or message,
            "message": message,
            "trace_id": getattr(record, "trace_id", None) or get_trace_id(),
            "request_id": get_request_id(),
            "run_id": get_run_id(),
            "operation_id": getattr(record, "operation_id", None) or get_operation_id(),
        }
        for field in _OBSERVABILITY_FIELDS - {
            "service",
            "event",
            "trace_id",
            "operation_id",
        }:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = sanitize(value)

        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in self._standard_fields
            and key not in _OBSERVABILITY_FIELDS
            and not key.startswith("_")
        }
        if extras:
            payload["context"] = sanitize(extras)
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(
    level: str = "INFO",
    *,
    service: str | None = None,
    logs_dir: Path | None = None,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 5,
) -> None:
    handlers: list[logging.Handler] = []

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(JsonFormatter(service=service))
    handlers.append(stream_handler)

    if service is not None and logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            logs_dir / f"{service}.jsonl",
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setFormatter(JsonFormatter(service=service))
        handlers.append(file_handler)

    root = logging.getLogger()
    root.handlers.clear()
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)

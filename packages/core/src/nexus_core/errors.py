from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from nexus_core.observability import record_event
from nexus_core.request_context import get_request_id, get_run_id


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None
    run_id: str | None
    details: dict[str, Any] | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorBody


@dataclass(slots=True)
class ApiError(Exception):
    code: str
    message: str
    status_code: int = 400
    details: dict[str, Any] | None = None


def _resolve_request_id(request: Request) -> str | None:
    request_id = getattr(request.state, "request_id", None)

    if isinstance(request_id, str):
        return request_id

    return get_request_id()


def _response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    request_id = _resolve_request_id(request)

    body = ErrorEnvelope(
        error=ErrorBody(
            code=code,
            message=message,
            request_id=request_id,
            run_id=get_run_id(),
            details=details,
        )
    )

    headers = {"X-Request-ID": request_id} if request_id is not None else None

    if details and isinstance(details.get("retry_after_seconds"), int):
        headers = {**(headers or {}), "Retry-After": str(details["retry_after_seconds"])}

    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(mode="json"),
        headers=headers,
    )


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(PoolTimeoutError)
    @app.exception_handler(OperationalError)
    async def database_error_handler(request: Request, exc: Exception) -> JSONResponse:
        busy = isinstance(exc, PoolTimeoutError) or (
            isinstance(exc, OperationalError)
            and (
                "database is locked" in str(exc.orig) or "database table is locked" in str(exc.orig)
            )
        )
        return _response(
            request,
            status_code=503 if busy else 500,
            code="DATABASE_BUSY" if busy else "INTERNAL_ERROR",
            message="The local database is busy. Try again shortly."
            if busy
            else "An internal error occurred.",
            details={"retryable": True, "retry_after_seconds": 1} if busy else None,
        )

    @app.exception_handler(ApiError)
    async def api_error_handler(
        request: Request,
        exc: ApiError,
    ) -> JSONResponse:
        record_event(
            "api.error",
            component="api",
            status="failed",
            error_code=exc.code,
            retryable=bool(exc.details and exc.details.get("retryable")),
            attributes={"status_code": exc.status_code},
        )
        return _response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(
        request: Request,
        _: Exception,
    ) -> JSONResponse:
        record_event(
            "api.error",
            component="api",
            status="failed",
            error_code="INTERNAL_ERROR",
            retryable=False,
            attributes={"status_code": 500},
        )
        return _response(
            request,
            status_code=500,
            code="INTERNAL_ERROR",
            message="An internal error occurred.",
        )

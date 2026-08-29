from __future__ import annotations

from contextvars import ContextVar, Token

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)
operation_id_var: ContextVar[str | None] = ContextVar("operation_id", default=None)


def bind_request_id(value: str) -> Token[str | None]:
    return request_id_var.set(value)


def reset_request_id(token: Token[str | None]) -> None:
    request_id_var.reset(token)


def bind_trace_id(value: str) -> Token[str | None]:
    return trace_id_var.set(value)


def reset_trace_id(token: Token[str | None]) -> None:
    trace_id_var.reset(token)


def bind_run_id(value: str) -> Token[str | None]:
    return run_id_var.set(value)


def reset_run_id(token: Token[str | None]) -> None:
    run_id_var.reset(token)


def bind_operation_id(value: str) -> Token[str | None]:
    return operation_id_var.set(value)


def reset_operation_id(token: Token[str | None]) -> None:
    operation_id_var.reset(token)


def get_request_id() -> str | None:
    return request_id_var.get()


def get_trace_id() -> str | None:
    return trace_id_var.get() or request_id_var.get()


def get_run_id() -> str | None:
    return run_id_var.get()


def get_operation_id() -> str | None:
    return operation_id_var.get()

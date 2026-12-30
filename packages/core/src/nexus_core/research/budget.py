from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.model_gateway.errors import ModelGatewayError
from nexus_core.model_gateway.gateway import ProviderTarget
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ResearchModelCallAttemptModel, ResearchRunModel, utc_now

_MILLION = Decimal(1_000_000)


class ResearchPriceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(min_length=1, max_length=100)
    model_key: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=2000)
    input_yuan_per_million: Decimal = Field(ge=0, le=100_000)
    output_yuan_per_million: Decimal = Field(ge=0, le=100_000)
    snapshot_label: str = Field(min_length=1, max_length=200)


class ResearchBudgetLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_requests: int = Field(default=24, ge=1, le=100)
    max_input_tokens: int = Field(default=500_000, ge=1, le=5_000_000)
    max_output_tokens: int = Field(default=65_536, ge=1, le=500_000)
    deadline_seconds: int = Field(default=300, ge=10, le=3600)
    max_cost_yuan: Decimal | None = Field(default=None, ge=0, le=100)
    prices: list[ResearchPriceSnapshot] = Field(default_factory=list, max_length=20)


def initial_budget_state(limits: ResearchBudgetLimits | None = None) -> str:
    return json.dumps({"limits": (limits or ResearchBudgetLimits()).model_dump(mode="json")})


def remaining_request_allowance(session: Session, run: ResearchRunModel) -> int:
    """Read authoritative physical attempts for optional work, including after restart."""
    state = _object(run.budget_state_json)
    raw_limits = state.get("limits")
    if not isinstance(raw_limits, dict) or not set(ResearchBudgetLimits.model_fields) <= set(
        raw_limits
    ):
        raise _error("RESEARCH_BUDGET_STATE_INVALID", "The persisted budget limits are incomplete.")
    try:
        limits = ResearchBudgetLimits.model_validate(raw_limits)
    except ValidationError as error:
        raise _error(
            "RESEARCH_BUDGET_STATE_INVALID", "The persisted budget limits are invalid."
        ) from error
    attempts = list(
        session.scalars(
            select(ResearchModelCallAttemptModel).where(
                ResearchModelCallAttemptModel.run_id == run.id
            )
        )
    )
    _totals(attempts)
    if any(item.status in {"reserved", "unknown"} for item in attempts):
        raise _error("RESEARCH_USAGE_UNKNOWN", "An earlier provider request has unsettled usage.")
    return max(0, limits.max_requests - len(attempts))


class ResearchRequestBudget:
    """Durable reservations for each physical non-streaming provider request.

    No prompt, response text or credential is stored. With no price configuration, token,
    request and time limits still apply, while monetary cost remains explicitly unknown.
    A monetary cap requires a matching provider/model/endpoint price snapshot.
    """

    def __init__(self, storage: StorageRuntime, run_id: str) -> None:
        self.storage = storage
        self.run_id = run_id

    def reserve(self, target: ProviderTarget, path: str, body: dict[str, Any]) -> str:
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        # UTF-8 bytes plus generous framing overhead bound supported byte-tokenized APIs.
        input_bound = len(encoded) + 4096
        embedding = path.endswith("/embeddings")
        output_bound = 0 if embedding else body.get("max_output_tokens", body.get("max_tokens"))
        if not isinstance(output_bound, int) or isinstance(output_bound, bool) or output_bound < 0:
            raise _error(
                "RESEARCH_OUTPUT_LIMIT_REQUIRED", "A bounded output token limit is required."
            )

        with self.storage.session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run = session.get(ResearchRunModel, self.run_id)
            if run is None:
                raise _error("RESEARCH_RUN_NOT_FOUND", "The research run no longer exists.")
            if run.cancel_requested or run.pause_requested or run.status in {"cancelled", "paused"}:
                raise _error(
                    "RESEARCH_CONTROL_REQUESTED", "Research execution control was requested."
                )
            state = _object(run.budget_state_json)
            raw_limits = state.get("limits")
            if not isinstance(raw_limits, dict) or not set(
                ResearchBudgetLimits.model_fields
            ) <= set(raw_limits):
                raise _error(
                    "RESEARCH_BUDGET_STATE_INVALID", "The persisted budget limits are incomplete."
                )
            try:
                limits = ResearchBudgetLimits.model_validate(raw_limits)
            except ValidationError as error:
                raise _error(
                    "RESEARCH_BUDGET_STATE_INVALID", "The persisted budget limits are invalid."
                ) from error
            now = utc_now()
            started_text = state.get("started_at")
            try:
                started = (
                    datetime.fromisoformat(started_text) if isinstance(started_text, str) else now
                )
                elapsed = (now - started).total_seconds()
            except (ValueError, TypeError) as error:
                raise _error(
                    "RESEARCH_BUDGET_STATE_INVALID", "The persisted budget deadline is invalid."
                ) from error
            state["started_at"] = started.isoformat()
            if elapsed >= limits.deadline_seconds:
                raise _error(
                    "RESEARCH_BUDGET_EXHAUSTED", "The research execution deadline was reached."
                )
            attempts = list(
                session.scalars(
                    select(ResearchModelCallAttemptModel).where(
                        ResearchModelCallAttemptModel.run_id == self.run_id
                    )
                )
            )
            if any(item.status in {"reserved", "unknown"} for item in attempts):
                raise _error(
                    "RESEARCH_USAGE_UNKNOWN", "An earlier provider request has unsettled usage."
                )
            totals = _totals(attempts)
            if (
                len(attempts) >= limits.max_requests
                or totals["input_tokens"] + input_bound > limits.max_input_tokens
                or totals["output_tokens"] + output_bound > limits.max_output_tokens
            ):
                raise _error(
                    "RESEARCH_BUDGET_EXHAUSTED", "The research request/token limit was reached."
                )

            price = next(
                (
                    item
                    for item in limits.prices
                    if item.provider_id == target.provider_id
                    and item.model_key == target.model_key
                    and item.base_url.rstrip("/") == target.base_url.rstrip("/")
                ),
                None,
            )
            if limits.max_cost_yuan is not None and price is None:
                raise _error(
                    "RESEARCH_PRICE_REQUIRED",
                    "A matching price snapshot is required for a cost cap.",
                )
            reserved = _cost_micros(input_bound, output_bound, price) if price else 0
            if limits.max_cost_yuan is not None and (
                any(item.status == "settled_unpriced" for item in attempts)
                or totals["cost_micros"] + reserved > int(limits.max_cost_yuan * _MILLION)
            ):
                raise _error(
                    "RESEARCH_BUDGET_EXHAUSTED", "The research estimated cost cap was reached."
                )
            attempt_id = str(uuid4())
            reservation = {
                "input_bound": input_bound,
                "output_bound": output_bound,
                "body_sha256": hashlib.sha256(encoded).hexdigest(),
                "price": price.model_dump(mode="json") if price else None,
                "embedding": embedding,
            }
            session.add(
                ResearchModelCallAttemptModel(
                    id=attempt_id,
                    run_id=self.run_id,
                    operation=path,
                    model_id=target.model_key,
                    status="reserved",
                    reserved_cost_micros=reserved,
                    actual_cost_micros=None,
                    request_id=None,
                    usage_json=json.dumps({"reservation": reservation}),
                    created_at=now,
                    updated_at=now,
                )
            )
            state["request_count"] = len(attempts) + 1
            state["reserved_cost_micros"] = reserved
            state["cost_is_estimate"] = True
            run.budget_state_json = json.dumps(state, ensure_ascii=False)
            session.commit()
            return attempt_id

    def settle(self, attempt_id: str, response: httpx.Response) -> None:
        problem: str | None = None
        with self.storage.session() as session:
            item = session.get(ResearchModelCallAttemptModel, attempt_id)
            if item is None or item.run_id != self.run_id or item.status != "reserved":
                raise _error(
                    "RESEARCH_BUDGET_STATE_INVALID", "The provider reservation is missing."
                )
            state = _object(item.usage_json)
            reservation = state.get("reservation", {})
            if not isinstance(reservation, dict):
                raise _error(
                    "RESEARCH_BUDGET_STATE_INVALID", "The persisted reservation is invalid."
                )
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            usage = payload.get("usage") if isinstance(payload, dict) else None
            rejected = 400 <= response.status_code < 500 and response.status_code != 408
            normalized = _usage(usage, embedding=bool(reservation.get("embedding")))
            if normalized is None and rejected:
                normalized = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            if normalized is None:
                item.status = "unknown"
                problem = "RESEARCH_USAGE_UNKNOWN"
            else:
                price_data = reservation.get("price")
                price = (
                    ResearchPriceSnapshot.model_validate(price_data)
                    if isinstance(price_data, dict)
                    else None
                )
                state["usage"] = normalized
                item.status = "settled" if price else "settled_unpriced"
                item.actual_cost_micros = (
                    _cost_micros(normalized["input_tokens"], normalized["output_tokens"], price)
                    if price
                    else None
                )
                if normalized["input_tokens"] > reservation.get("input_bound", 0) or normalized[
                    "output_tokens"
                ] > reservation.get("output_bound", 0):
                    item.status = "unknown"
                    problem = "RESEARCH_USAGE_BOUND_EXCEEDED"
            item.request_id = response.headers.get("x-request-id")
            item.usage_json = json.dumps(state, ensure_ascii=False)
            item.updated_at = utc_now()
            session.flush()
            self._update_summary(session, item.run_id)
            session.commit()
        if problem:
            raise _error(problem, "Provider usage is incomplete or exceeds the reserved bound.")

    def mark_unknown(self, attempt_id: str) -> None:
        with self.storage.session() as session:
            item = session.get(ResearchModelCallAttemptModel, attempt_id)
            if item is not None and item.run_id == self.run_id and item.status == "reserved":
                item.status = "unknown"
                item.updated_at = utc_now()
                session.flush()
                self._update_summary(session, item.run_id)
                session.commit()

    @staticmethod
    def _update_summary(session: Any, run_id: str) -> None:
        run = session.get(ResearchRunModel, run_id)
        if run is None:
            return
        attempts = list(
            session.scalars(
                select(ResearchModelCallAttemptModel).where(
                    ResearchModelCallAttemptModel.run_id == run_id
                )
            )
        )
        totals = _totals(attempts)
        state = _object(run.budget_state_json)
        state.update(totals)
        state["request_count"] = len(attempts)
        state["unknown_requests"] = sum(item.status in {"reserved", "unknown"} for item in attempts)
        state["reserved_cost_micros"] = sum(
            item.reserved_cost_micros for item in attempts if item.status in {"reserved", "unknown"}
        )
        state["monetary_cost_known"] = all(item.status == "settled" for item in attempts)
        state["cost_is_estimate"] = True
        run.budget_state_json = json.dumps(state, ensure_ascii=False)


def _usage(value: Any, *, embedding: bool) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    input_tokens = value.get("input_tokens", value.get("prompt_tokens"))
    output_tokens = 0 if embedding else value.get("output_tokens", value.get("completion_tokens"))
    if not isinstance(input_tokens, int) or isinstance(input_tokens, bool) or input_tokens < 0:
        return None
    if not isinstance(output_tokens, int) or isinstance(output_tokens, bool) or output_tokens < 0:
        return None
    total = value.get("total_tokens", input_tokens + output_tokens)
    if (
        not isinstance(total, int)
        or isinstance(total, bool)
        or total != input_tokens + output_tokens
    ):
        return None
    return {"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": total}


def _totals(attempts: list[ResearchModelCallAttemptModel]) -> dict[str, int]:
    result = {"input_tokens": 0, "output_tokens": 0, "cost_micros": 0}
    for item in attempts:
        if item.status not in {"reserved", "unknown", "settled", "settled_unpriced"}:
            raise _error("RESEARCH_BUDGET_STATE_INVALID", "A persisted request status is invalid.")
        data = _object(item.usage_json)
        usage = data.get("usage", {})
        if (
            item.status in {"settled", "settled_unpriced"}
            and _usage(usage, embedding=False) is None
        ):
            raise _error("RESEARCH_BUDGET_STATE_INVALID", "A settled request has incomplete usage.")
        if item.status == "settled" and item.actual_cost_micros is None:
            raise _error("RESEARCH_BUDGET_STATE_INVALID", "A priced request has no settled cost.")
        if isinstance(usage, dict):
            result["input_tokens"] += int(usage.get("input_tokens", 0))
            result["output_tokens"] += int(usage.get("output_tokens", 0))
        result["cost_micros"] += (
            item.actual_cost_micros
            if item.actual_cost_micros is not None
            else item.reserved_cost_micros
        )
    return result


def _cost_micros(input_tokens: int, output_tokens: int, price: ResearchPriceSnapshot) -> int:
    value = (
        Decimal(input_tokens) * price.input_yuan_per_million
        + Decimal(output_tokens) * price.output_yuan_per_million
    )
    return math.ceil(value.quantize(Decimal("1"), rounding=ROUND_CEILING))


def _object(text: str | None) -> dict[str, Any]:
    try:
        value = json.loads(text) if text is not None else None
    except (ValueError, TypeError) as error:
        raise _error(
            "RESEARCH_BUDGET_STATE_INVALID", "The persisted budget data cannot be parsed."
        ) from error
    if not isinstance(value, dict):
        raise _error("RESEARCH_BUDGET_STATE_INVALID", "The persisted budget data is not an object.")
    return value


def _error(code: str, message: str) -> ModelGatewayError:
    return ModelGatewayError(code=code, message=message, retryable=False)

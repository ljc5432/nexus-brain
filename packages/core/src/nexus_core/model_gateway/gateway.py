from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from nexus_core.concurrency import CapacityError, ModelAdmission
from nexus_core.model_gateway.errors import ModelGatewayError, error_for_status
from nexus_core.model_gateway.request_guard import current_request_guard
from nexus_core.model_gateway.schemas import (
    GenerationRead,
    ProviderType,
    StreamEvent,
    UsageRead,
)

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ProviderTarget:
    provider_id: str
    provider_type: ProviderType
    base_url: str
    timeout_seconds: int
    max_retries: int
    model_key: str
    credential: str | None


def provider_endpoint(base_url: str, path: str) -> str:
    """Join provider API roots while accepting the common optional trailing /v1 convention."""

    base = base_url.rstrip("/")
    if base.endswith("/v1") and path.startswith("/v1/"):
        return f"{base}{path[3:]}"
    return f"{base}{path}"


class ModelGateway:
    """Provider-neutral transport for generation, streaming, embeddings and health checks.

    Business code depends on this contract rather than on a vendor SDK. OpenAI uses the Responses
    API while generic OpenAI-compatible servers use Chat Completions; both are normalized into the
    same Nexus-Brain response/event types.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        sleep: Sleep = asyncio.sleep,
        backoff_base_seconds: float = 0.25,
        admission: ModelAdmission | None = None,
    ) -> None:
        self.client = client
        self.sleep = sleep
        self.backoff_base_seconds = backoff_base_seconds
        self.admission = admission

    @asynccontextmanager
    async def _slot(self) -> AsyncIterator[None]:
        try:
            if self.admission is None:
                yield
            else:
                async with self.admission.slot():
                    yield
        except CapacityError as error:
            raise ModelGatewayError(
                code="MODEL_BUSY",
                message="Local model capacity is busy. Try again shortly.",
                retryable=True,
            ) from error

    async def list_models(self, target: ProviderTarget) -> list[str]:
        response = await self._request(target, "GET", "/v1/models")
        payload = self._json_object(response)
        data = payload.get("data")
        if not isinstance(data, list):
            raise self._malformed_response()
        model_ids = [item.get("id") for item in data if isinstance(item, dict)]
        return sorted({item for item in model_ids if isinstance(item, str) and item})

    async def generate(
        self,
        target: ProviderTarget,
        *,
        input_text: str,
        max_output_tokens: int | None,
        temperature: float | None,
    ) -> GenerationRead:
        if target.provider_type == "openai":
            body: dict[str, Any] = {"model": target.model_key, "input": input_text}
            if max_output_tokens is not None:
                body["max_output_tokens"] = max_output_tokens
            if temperature is not None:
                body["temperature"] = temperature
            response = await self._request(target, "POST", "/v1/responses", json_body=body)
            payload = self._json_object(response)
            return GenerationRead(
                text=self._responses_text(payload),
                usage=self._responses_usage(payload.get("usage")),
                provider_request_id=response.headers.get("x-request-id"),
            )

        body = {
            "model": target.model_key,
            "messages": [{"role": "user", "content": input_text}],
        }
        if max_output_tokens is not None:
            body["max_tokens"] = max_output_tokens
        if temperature is not None:
            body["temperature"] = temperature
        response = await self._request(target, "POST", "/v1/chat/completions", json_body=body)
        payload = self._json_object(response)
        return GenerationRead(
            text=self._chat_text(payload),
            usage=self._chat_usage(payload.get("usage")),
            provider_request_id=response.headers.get("x-request-id"),
        )

    async def generate_structured(
        self,
        target: ProviderTarget,
        *,
        input_text: str,
        schema_name: str,
        json_schema: dict[str, Any],
        max_output_tokens: int | None,
        temperature: float | None,
    ) -> GenerationRead:
        """Generate JSON that is validated against a caller-supplied JSON Schema.

        The first-party OpenAI transport uses native JSON Schema enforcement through Responses.
        Generic OpenAI-compatible Chat Completions use the broader ``json_object`` contract and
        receive the schema as an explicit instruction. ``ModelService`` remains the final typed
        boundary by validating the returned JSON with the caller's Pydantic model.
        """

        if target.provider_type == "openai":
            body: dict[str, Any] = {
                "model": target.model_key,
                "input": input_text,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": schema_name,
                        "schema": json_schema,
                        "strict": True,
                    }
                },
            }
            if max_output_tokens is not None:
                body["max_output_tokens"] = max_output_tokens
            if temperature is not None:
                body["temperature"] = temperature
            response = await self._request(target, "POST", "/v1/responses", json_body=body)
            payload = self._json_object(response)
            return GenerationRead(
                text=self._responses_text(payload),
                usage=self._responses_usage(payload.get("usage")),
                provider_request_id=response.headers.get("x-request-id"),
            )

        schema_text = json.dumps(json_schema, ensure_ascii=False, separators=(",", ":"))
        structured_instruction = (
            "Return ONLY one valid JSON object and do not return an empty response. "
            f"The JSON object must conform to the schema named {schema_name!r}. "
            "The response must begin with '{' and end with '}'. "
            "Do not include Markdown fences, prose, comments, or fields outside the schema. "
            f"JSON Schema: {schema_text}"
        )
        body = {
            "model": target.model_key,
            "messages": [
                {"role": "system", "content": structured_instruction},
                {"role": "user", "content": input_text},
            ],
            "response_format": {"type": "json_object"},
        }
        if max_output_tokens is not None:
            body["max_tokens"] = max_output_tokens
        if temperature is not None:
            body["temperature"] = temperature
        response = await self._request(target, "POST", "/v1/chat/completions", json_body=body)
        payload = self._json_object(response)
        return GenerationRead(
            text=self._chat_text(payload),
            usage=self._chat_usage(payload.get("usage")),
            provider_request_id=response.headers.get("x-request-id"),
        )

    async def embed(
        self, target: ProviderTarget, *, inputs: list[str]
    ) -> tuple[list[list[float]], UsageRead]:
        response = await self._request(
            target,
            "POST",
            "/v1/embeddings",
            json_body={"model": target.model_key, "input": inputs},
        )
        payload = self._json_object(response)
        data = payload.get("data")
        if not isinstance(data, list):
            raise self._malformed_response()

        vectors: list[list[float]] = []
        for item in sorted(
            (value for value in data if isinstance(value, dict)),
            key=lambda value: int(value.get("index", 0)),
        ):
            vector = item.get("embedding")
            if not isinstance(vector, list) or not all(
                isinstance(value, int | float) for value in vector
            ):
                raise self._malformed_response()
            vectors.append([float(value) for value in vector])
        if len(vectors) != len(inputs):
            raise self._malformed_response()
        return vectors, self._chat_usage(payload.get("usage"))

    async def stream(
        self,
        target: ProviderTarget,
        *,
        input_text: str,
        max_output_tokens: int | None,
        temperature: float | None,
    ) -> AsyncGenerator[StreamEvent, None]:
        # Own the slot until the stream is exhausted, closed or cancelled, not just headers.
        async with (
            self._slot(),
            aclosing(
                self._stream(
                    target,
                    input_text=input_text,
                    max_output_tokens=max_output_tokens,
                    temperature=temperature,
                )
            ) as events,
        ):
            async for event in events:
                yield event

    async def _stream(
        self,
        target: ProviderTarget,
        *,
        input_text: str,
        max_output_tokens: int | None,
        temperature: float | None,
    ) -> AsyncGenerator[StreamEvent, None]:
        if target.provider_type == "openai":
            body: dict[str, Any] = {
                "model": target.model_key,
                "input": input_text,
                "stream": True,
            }
            if max_output_tokens is not None:
                body["max_output_tokens"] = max_output_tokens
            if temperature is not None:
                body["temperature"] = temperature
            path = "/v1/responses"
        else:
            body = {
                "model": target.model_key,
                "messages": [{"role": "user", "content": input_text}],
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if max_output_tokens is not None:
                body["max_tokens"] = max_output_tokens
            if temperature is not None:
                body["temperature"] = temperature
            path = "/v1/chat/completions"

        # Streaming retries are safe only before headers arrive. Once deltas are emitted, replaying
        # the request could duplicate visible output, so the stream itself is never auto-replayed.
        try:
            async with self.client.stream(
                "POST",
                provider_endpoint(target.base_url, path),
                headers=self._headers(target),
                json=body,
                timeout=target.timeout_seconds,
            ) as response:
                if not response.is_success:
                    raise error_for_status(response.status_code)

                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        payload = json.loads(data)
                    except json.JSONDecodeError as error:
                        raise self._malformed_response() from error
                    if not isinstance(payload, dict):
                        raise self._malformed_response()

                    event = (
                        self._openai_stream_event(payload)
                        if target.provider_type == "openai"
                        else self._chat_stream_event(payload)
                    )
                    if event is not None:
                        yield event
                        if event.type == "error":
                            return
        except httpx.TimeoutException as error:
            raise ModelGatewayError(
                code="MODEL_TIMEOUT",
                message="The model provider request timed out.",
                retryable=True,
            ) from error
        except httpx.RequestError as error:
            raise ModelGatewayError(
                code="MODEL_UNAVAILABLE",
                message="The model provider could not be reached.",
                retryable=True,
            ) from error

        yield StreamEvent(type="completed")

    async def _request(
        self,
        target: ProviderTarget,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        # A logical call owns one slot across all retries/backoff; retries cannot fan out.
        async with self._slot():
            return await self._request_unlimited(target, method, path, json_body=json_body)

    async def _request_unlimited(
        self,
        target: ProviderTarget,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        attempts = target.max_retries + 1
        last_error: ModelGatewayError | None = None
        for attempt in range(attempts):
            guard = current_request_guard() if method == "POST" and json_body is not None else None
            attempt_id = guard.reserve(target, path, json_body or {}) if guard is not None else None
            try:
                response = await self.client.request(
                    method,
                    provider_endpoint(target.base_url, path),
                    headers=self._headers(target),
                    json=json_body,
                    timeout=target.timeout_seconds,
                )
                if guard is not None and attempt_id is not None:
                    guard.settle(attempt_id, response)
                if response.is_success:
                    return response
                error = error_for_status(response.status_code)
            except httpx.TimeoutException as exc:
                if guard is not None and attempt_id is not None:
                    guard.mark_unknown(attempt_id)
                error = ModelGatewayError(
                    code="MODEL_TIMEOUT",
                    message="The model provider request timed out.",
                    retryable=True,
                )
                error.__cause__ = exc
            except httpx.RequestError as exc:
                if guard is not None and attempt_id is not None:
                    guard.mark_unknown(attempt_id)
                error = ModelGatewayError(
                    code="MODEL_UNAVAILABLE",
                    message="The model provider could not be reached.",
                    retryable=True,
                )
                error.__cause__ = exc
            except BaseException:
                if guard is not None and attempt_id is not None:
                    guard.mark_unknown(attempt_id)
                raise

            last_error = error
            if not error.retryable or attempt >= attempts - 1:
                raise error
            await self.sleep(self.backoff_base_seconds * (2**attempt))

        raise last_error or self._malformed_response()

    @staticmethod
    def _headers(target: ProviderTarget) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if target.credential is not None:
            headers["Authorization"] = f"Bearer {target.credential}"
        return headers

    @staticmethod
    def _json_object(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as error:
            raise ModelGateway._malformed_response() from error
        if not isinstance(payload, dict):
            raise ModelGateway._malformed_response()
        return payload

    @staticmethod
    def _responses_text(payload: dict[str, Any]) -> str:
        direct = payload.get("output_text")
        if isinstance(direct, str):
            return direct

        parts: list[str] = []
        output = payload.get("output")
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict):
                    continue
                content = item.get("content")
                if not isinstance(content, list):
                    continue
                for chunk in content:
                    if isinstance(chunk, dict) and isinstance(chunk.get("text"), str):
                        parts.append(chunk["text"])
        if not parts:
            raise ModelGateway._malformed_response()
        return "".join(parts)

    @staticmethod
    def _chat_text(payload: dict[str, Any]) -> str:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ModelGateway._malformed_response()
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise ModelGateway._malformed_response()
        content = message.get("content")
        if not isinstance(content, str):
            raise ModelGateway._malformed_response()
        return content

    @staticmethod
    def _responses_usage(value: object) -> UsageRead:
        if not isinstance(value, dict):
            return UsageRead()
        return UsageRead(
            input_tokens=ModelGateway._optional_int(value.get("input_tokens")),
            output_tokens=ModelGateway._optional_int(value.get("output_tokens")),
            total_tokens=ModelGateway._optional_int(value.get("total_tokens")),
        )

    @staticmethod
    def _chat_usage(value: object) -> UsageRead:
        if not isinstance(value, dict):
            return UsageRead()
        return UsageRead(
            input_tokens=ModelGateway._optional_int(value.get("prompt_tokens")),
            output_tokens=ModelGateway._optional_int(value.get("completion_tokens")),
            total_tokens=ModelGateway._optional_int(value.get("total_tokens")),
        )

    @staticmethod
    def _openai_stream_event(payload: dict[str, Any]) -> StreamEvent | None:
        event_type = payload.get("type")
        if event_type == "response.output_text.delta" and isinstance(payload.get("delta"), str):
            return StreamEvent(type="delta", delta=payload["delta"])
        if event_type == "response.completed":
            response = payload.get("response")
            usage = response.get("usage") if isinstance(response, dict) else None
            return StreamEvent(type="usage", usage=ModelGateway._responses_usage(usage))
        if event_type in {"error", "response.failed", "response.incomplete"}:
            return StreamEvent(
                type="error",
                code="MODEL_PROVIDER_ERROR",
                message="The model provider stream failed before completion.",
            )
        return None

    @staticmethod
    def _chat_stream_event(payload: dict[str, Any]) -> StreamEvent | None:
        if "error" in payload:
            return StreamEvent(
                type="error",
                code="MODEL_PROVIDER_ERROR",
                message="The model provider stream failed before completion.",
            )
        choices = payload.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            delta = choices[0].get("delta")
            if isinstance(delta, dict) and isinstance(delta.get("content"), str):
                return StreamEvent(type="delta", delta=delta["content"])
        if "usage" in payload:
            return StreamEvent(type="usage", usage=ModelGateway._chat_usage(payload.get("usage")))
        return None

    @staticmethod
    def _optional_int(value: object) -> int | None:
        return int(value) if isinstance(value, int) else None

    @staticmethod
    def _malformed_response() -> ModelGatewayError:
        return ModelGatewayError(
            code="MODEL_PROVIDER_ERROR",
            message="The model provider returned an unsupported response shape.",
        )

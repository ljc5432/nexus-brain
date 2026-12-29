from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from contextlib import aclosing
from time import perf_counter
from typing import cast
from uuid import uuid4

from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.model_gateway.credentials import CredentialStoreError
from nexus_core.model_gateway.errors import ModelGatewayError
from nexus_core.model_gateway.gateway import ProviderTarget
from nexus_core.model_gateway.repository import (
    ModelProfileRepository,
    ModelProviderRepository,
    ModelSettingsRepository,
)
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.model_gateway.schemas import (
    CredentialStatusRead,
    EmbeddingRead,
    GenerationRead,
    GenerationRequest,
    ModelCapabilities,
    ModelCreate,
    ModelRead,
    ModelSettingsRead,
    ModelSettingsUpdate,
    ModelUpdate,
    ProviderConnectivityRead,
    ProviderCreate,
    ProviderRead,
    ProviderType,
    ProviderUpdate,
    StreamEvent,
    StructuredGenerationResult,
    UsageRead,
)
from nexus_core.observability import record_event
from nexus_core.storage.models import ModelProfileModel, ModelProviderModel, utc_now


def _elapsed_ms(started: float) -> int:
    return max(0, round((perf_counter() - started) * 1000))


def normalized_name_key(value: str) -> str:
    return " ".join(value.split()).casefold()


_STRUCTURED_SCHEMA_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")
_STRUCTURED_EMPTY_RETRY_LIMIT = 1


def structured_schema_name(value: str) -> str:
    cleaned = _STRUCTURED_SCHEMA_NAME_RE.sub("_", value).strip("_-")[:64]
    return cleaned or "structured_output"


class ModelService:
    """Business rules for provider configuration, model registry and model execution."""

    def __init__(self, session: Session, runtime: ModelGatewayRuntime) -> None:
        self.session = session
        self.runtime = runtime
        self.providers = ModelProviderRepository(session)
        self.models = ModelProfileRepository(session)
        self.settings = ModelSettingsRepository(session)

    def list_providers(self) -> list[ProviderRead]:
        return [self._provider_read(item) for item in self.providers.list()]

    def get_provider(self, provider_id: str) -> ProviderRead:
        return self._provider_read(self._require_provider(provider_id))

    def create_provider(self, payload: ProviderCreate) -> ProviderRead:
        now = utc_now()
        provider = ModelProviderModel(
            id=str(uuid4()),
            name=payload.name,
            name_key=normalized_name_key(payload.name),
            provider_type=payload.provider_type,
            base_url=payload.base_url,
            timeout_seconds=payload.timeout_seconds,
            max_retries=payload.max_retries,
            requires_credential=payload.requires_credential,
            enabled=True,
            created_at=now,
            updated_at=now,
        )
        self.providers.add(provider)
        self._commit_or_conflict(
            "MODEL_PROVIDER_NAME_CONFLICT",
            "A provider with this name already exists.",
        )
        return self._provider_read(provider)

    def update_provider(self, provider_id: str, payload: ProviderUpdate) -> ProviderRead:
        provider = self._require_provider(provider_id)
        if "name" in payload.model_fields_set and payload.name is not None:
            provider.name = payload.name
            provider.name_key = normalized_name_key(payload.name)
        if "base_url" in payload.model_fields_set and payload.base_url is not None:
            provider.base_url = payload.base_url
        if "timeout_seconds" in payload.model_fields_set and payload.timeout_seconds is not None:
            provider.timeout_seconds = payload.timeout_seconds
        if "max_retries" in payload.model_fields_set and payload.max_retries is not None:
            provider.max_retries = payload.max_retries
        if (
            "requires_credential" in payload.model_fields_set
            and payload.requires_credential is not None
        ):
            if provider.provider_type == "openai" and not payload.requires_credential:
                raise ApiError(
                    code="MODEL_PROVIDER_INVALID",
                    message="OpenAI providers require credentials.",
                    status_code=422,
                )
            provider.requires_credential = payload.requires_credential
        if "enabled" in payload.model_fields_set and payload.enabled is not None:
            provider.enabled = payload.enabled
            if not provider.enabled:
                self._clear_defaults_for_provider(provider.id)
        provider.updated_at = utc_now()
        self._commit_or_conflict(
            "MODEL_PROVIDER_NAME_CONFLICT",
            "A provider with this name already exists.",
        )
        return self._provider_read(provider)

    def delete_provider(self, provider_id: str) -> None:
        provider = self._require_provider(provider_id)
        if self.models.count_for_provider(provider_id) > 0:
            raise ApiError(
                code="MODEL_PROVIDER_HAS_MODELS",
                message="Remove registered models before deleting this provider.",
                status_code=409,
            )

        # Delete the OS credential first. If the later SQLite commit fails, the safe failure mode is
        # an existing provider that needs its credential configured again, rather than an orphaned
        # secret that no longer has a visible provider record.
        try:
            self.runtime.credential_store.delete(provider_id)
        except CredentialStoreError as error:
            raise ApiError(
                code="CREDENTIAL_STORE_UNAVAILABLE",
                message="The operating-system credential store is unavailable.",
                status_code=503,
            ) from error

        self.providers.delete(provider)
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            raise ApiError(
                code="MODEL_PROVIDER_DELETE_CONFLICT",
                message="The provider could not be deleted because it is still referenced.",
                status_code=409,
            ) from error

    def set_credential(self, provider_id: str, secret: str) -> CredentialStatusRead:
        self._require_provider(provider_id)
        # API keys are often pasted from a browser or password manager. Trim surrounding
        # whitespace so an accidental newline is not persisted as part of the Bearer token.
        normalized_secret = secret.strip()
        if not normalized_secret:
            raise ApiError(
                code="MODEL_CREDENTIAL_INVALID",
                message="The provider credential cannot be blank.",
                status_code=422,
            )
        try:
            self.runtime.credential_store.set(provider_id, normalized_secret)
        except CredentialStoreError as error:
            raise ApiError(
                code="CREDENTIAL_STORE_UNAVAILABLE",
                message="The operating-system credential store is unavailable.",
                status_code=503,
            ) from error
        return CredentialStatusRead(provider_id=provider_id, has_credential=True)

    def delete_credential(self, provider_id: str) -> CredentialStatusRead:
        self._require_provider(provider_id)
        try:
            self.runtime.credential_store.delete(provider_id)
        except CredentialStoreError as error:
            raise ApiError(
                code="CREDENTIAL_STORE_UNAVAILABLE",
                message="The operating-system credential store is unavailable.",
                status_code=503,
            ) from error
        return CredentialStatusRead(provider_id=provider_id, has_credential=False)

    def list_models(self, provider_id: str | None = None) -> list[ModelRead]:
        return [self._model_read(item) for item in self.models.list(provider_id)]

    def create_model(self, payload: ModelCreate) -> ModelRead:
        self._require_provider(payload.provider_id)
        now = utc_now()
        capabilities = payload.capabilities
        model = ModelProfileModel(
            id=str(uuid4()),
            provider_id=payload.provider_id,
            model_key=payload.model_key,
            display_name=payload.display_name,
            can_generate=capabilities.text_generation,
            can_stream=capabilities.streaming,
            can_embed=capabilities.embeddings,
            can_tools=capabilities.tools,
            can_structured_output=capabilities.structured_output,
            enabled=True,
            created_at=now,
            updated_at=now,
        )
        self.models.add(model)
        self._commit_or_conflict("MODEL_KEY_CONFLICT", "This provider already has that model key.")
        return self._model_read(model)

    def update_model(self, model_id: str, payload: ModelUpdate) -> ModelRead:
        model = self._require_model(model_id)
        if "display_name" in payload.model_fields_set:
            model.display_name = payload.display_name
        if payload.capabilities is not None:
            model.can_generate = payload.capabilities.text_generation
            model.can_stream = payload.capabilities.streaming
            model.can_embed = payload.capabilities.embeddings
            model.can_tools = payload.capabilities.tools
            model.can_structured_output = payload.capabilities.structured_output
        if "enabled" in payload.model_fields_set and payload.enabled is not None:
            model.enabled = payload.enabled
        self._clear_invalid_defaults_for_model(model)
        model.updated_at = utc_now()
        self.session.commit()
        return self._model_read(model)

    def delete_model(self, model_id: str) -> None:
        model = self._require_model(model_id)
        state = self.settings.state()

        # Defaults and deletion are committed together so the registry can never leave a dangling
        # application-level model binding behind.
        if state.default_generation_model_id == model.id:
            state.default_generation_model_id = None
        if state.default_embedding_model_id == model.id:
            state.default_embedding_model_id = None
        state.updated_at = utc_now()

        self.models.delete(model)
        self.session.commit()

    def get_settings(self) -> ModelSettingsRead:
        state = self.settings.state()
        return ModelSettingsRead(
            default_generation_model_id=state.default_generation_model_id,
            default_embedding_model_id=state.default_embedding_model_id,
        )

    def update_settings(self, payload: ModelSettingsUpdate) -> ModelSettingsRead:
        state = self.settings.state()
        if "default_generation_model_id" in payload.model_fields_set:
            if payload.default_generation_model_id is not None:
                model = self._require_usable_model(payload.default_generation_model_id)
                self._require_enabled_provider(model.provider_id)
                if not model.can_generate:
                    raise ApiError(
                        code="MODEL_CAPABILITY_REQUIRED",
                        message="The selected model does not support text generation.",
                        status_code=409,
                    )
            state.default_generation_model_id = payload.default_generation_model_id
        if "default_embedding_model_id" in payload.model_fields_set:
            if payload.default_embedding_model_id is not None:
                model = self._require_usable_model(payload.default_embedding_model_id)
                self._require_enabled_provider(model.provider_id)
                if not model.can_embed:
                    raise ApiError(
                        code="MODEL_CAPABILITY_REQUIRED",
                        message="The selected model does not support embeddings.",
                        status_code=409,
                    )
            state.default_embedding_model_id = payload.default_embedding_model_id
        state.updated_at = utc_now()
        self.session.commit()
        return self.get_settings()

    async def test_connectivity(self, provider_id: str) -> ProviderConnectivityRead:
        provider = self._require_enabled_provider(provider_id)
        target = self._target_for_provider(provider, model_key="__connectivity__")
        try:
            models = await self.runtime.gateway.list_models(target)
        except ModelGatewayError as error:
            raise self._api_error(error) from error
        return ProviderConnectivityRead(
            provider_id=provider.id,
            connected=True,
            discovered_models=models[:100],
        )

    async def generate(self, payload: GenerationRequest) -> GenerationRead:
        started = perf_counter()
        target = self._target_for_model(payload.model_id, capability="generation")
        try:
            result = await self.runtime.gateway.generate(
                target,
                input_text=payload.input,
                max_output_tokens=payload.max_output_tokens,
                temperature=payload.temperature,
            )
        except ModelGatewayError as error:
            record_event(
                "model.generate.failed",
                component="model_gateway",
                status="failed",
                duration_ms=_elapsed_ms(started),
                metric="model.generate",
                error_code=error.code,
                attributes={"model_id": payload.model_id, "input_chars": len(payload.input)},
            )
            raise self._api_error(error) from error
        record_event(
            "model.generate.completed",
            component="model_gateway",
            duration_ms=_elapsed_ms(started),
            metric="model.generate",
            attributes={"model_id": payload.model_id, "input_chars": len(payload.input)},
        )
        return result

    async def generate_structured[StructuredModelT: BaseModel](
        self,
        *,
        model_id: str,
        input_text: str,
        response_model: type[StructuredModelT],
        max_output_tokens: int | None = None,
        temperature: float | None = 0.0,
        schema_name: str | None = None,
    ) -> StructuredGenerationResult[StructuredModelT]:
        """Generate and validate a strict Pydantic response without leaking raw model JSON."""

        started = perf_counter()
        target = self._target_for_model(model_id, capability="structured_output")
        output_schema_name = structured_schema_name(schema_name or response_model.__name__)
        usage_attempts: list[UsageRead] = []
        structured_retries = 0

        while True:
            try:
                result = await self.runtime.gateway.generate_structured(
                    target,
                    input_text=input_text,
                    schema_name=output_schema_name,
                    json_schema=response_model.model_json_schema(),
                    max_output_tokens=max_output_tokens,
                    temperature=temperature,
                )
            except ModelGatewayError as error:
                record_event(
                    "model.generate_structured.failed",
                    component="model_gateway",
                    status="failed",
                    duration_ms=_elapsed_ms(started),
                    metric="model.generate_structured",
                    error_code=error.code,
                    attributes={
                        "model_id": model_id,
                        "input_chars": len(input_text),
                        "schema_name": output_schema_name,
                        "structured_retries": structured_retries,
                    },
                )
                raise self._api_error(error) from error

            usage_attempts.append(result.usage)
            if result.text.strip():
                break
            if structured_retries >= _STRUCTURED_EMPTY_RETRY_LIMIT:
                record_event(
                    "model.generate_structured.failed",
                    component="model_gateway",
                    status="failed",
                    duration_ms=_elapsed_ms(started),
                    metric="model.generate_structured",
                    error_code="MODEL_STRUCTURED_OUTPUT_EMPTY",
                    attributes={
                        "model_id": model_id,
                        "input_chars": len(input_text),
                        "schema_name": output_schema_name,
                        "structured_retries": structured_retries,
                    },
                )
                raise ApiError(
                    code="MODEL_STRUCTURED_OUTPUT_EMPTY",
                    message="The model returned an empty structured response.",
                    status_code=502,
                )

            structured_retries += 1
            record_event(
                "model.generate_structured.retry",
                component="model_gateway",
                status="degraded",
                duration_ms=_elapsed_ms(started),
                metric="model.generate_structured",
                error_code="MODEL_STRUCTURED_OUTPUT_EMPTY",
                retryable=True,
                attributes={
                    "model_id": model_id,
                    "input_chars": len(input_text),
                    "schema_name": output_schema_name,
                    "structured_retries": structured_retries,
                },
            )

        try:
            parsed = response_model.model_validate_json(result.text)
        except ValidationError as error:
            record_event(
                "model.generate_structured.failed",
                component="model_gateway",
                status="failed",
                duration_ms=_elapsed_ms(started),
                metric="model.generate_structured",
                error_code="MODEL_STRUCTURED_OUTPUT_INVALID",
                attributes={
                    "model_id": model_id,
                    "input_chars": len(input_text),
                    "schema_name": output_schema_name,
                    "structured_retries": structured_retries,
                },
            )
            raise ApiError(
                code="MODEL_STRUCTURED_OUTPUT_INVALID",
                message="The model returned structured output that failed schema validation.",
                status_code=502,
            ) from error

        record_event(
            "model.generate_structured.completed",
            component="model_gateway",
            duration_ms=_elapsed_ms(started),
            metric="model.generate_structured",
            attributes={
                "model_id": model_id,
                "input_chars": len(input_text),
                "schema_name": output_schema_name,
                "structured_retries": structured_retries,
            },
        )
        return StructuredGenerationResult(
            output=parsed,
            usage=self._combined_usage(usage_attempts),
            provider_request_id=result.provider_request_id,
        )

    async def embed(self, model_id: str, inputs: list[str]) -> EmbeddingRead:
        started = perf_counter()
        target = self._target_for_model(model_id, capability="embedding")
        input_chars = sum(len(item) for item in inputs)
        try:
            vectors, usage = await self.runtime.gateway.embed(target, inputs=inputs)
        except ModelGatewayError as error:
            record_event(
                "model.embed.failed",
                component="model_gateway",
                status="failed",
                duration_ms=_elapsed_ms(started),
                metric="model.embed",
                error_code=error.code,
                attributes={
                    "model_id": model_id,
                    "input_count": len(inputs),
                    "input_chars": input_chars,
                },
            )
            raise self._api_error(error) from error
        record_event(
            "model.embed.completed",
            component="model_gateway",
            duration_ms=_elapsed_ms(started),
            metric="model.embed",
            attributes={
                "model_id": model_id,
                "input_count": len(inputs),
                "input_chars": input_chars,
                "vector_count": len(vectors),
            },
        )
        return EmbeddingRead(vectors=vectors, usage=usage)

    async def stream(self, payload: GenerationRequest) -> AsyncGenerator[StreamEvent, None]:
        # Once a streaming HTTP response starts, changing its status code is no longer possible.
        # Therefore stream failures are normalized into explicit error events instead of abruptly
        # terminating the transport with provider-specific exceptions.
        started = perf_counter()
        first_delta_ms: int | None = None
        error_code: str | None = None
        try:
            target = self._target_for_model(payload.model_id, capability="streaming")
            async with aclosing(
                self.runtime.gateway.stream(
                    target,
                    input_text=payload.input,
                    max_output_tokens=payload.max_output_tokens,
                    temperature=payload.temperature,
                )
            ) as model_events:
                async for event in model_events:
                    if event.type == "delta" and event.delta and first_delta_ms is None:
                        first_delta_ms = _elapsed_ms(started)
                    if event.type == "error":
                        error_code = event.code or "MODEL_STREAM_FAILED"
                    yield event
        except ApiError as error:
            error_code = error.code
            yield StreamEvent(type="error", code=error.code, message=error.message)
        except ModelGatewayError as error:
            error_code = error.code
            yield StreamEvent(type="error", code=error.code, message=error.message)
        finally:
            record_event(
                "model.stream.failed" if error_code else "model.stream.completed",
                component="model_gateway",
                status="failed" if error_code else "ok",
                duration_ms=_elapsed_ms(started),
                metric="model.stream",
                error_code=error_code,
                attributes={
                    "model_id": payload.model_id,
                    "input_chars": len(payload.input),
                    "ttft_ms": first_delta_ms,
                },
            )

    def _clear_defaults_for_provider(self, provider_id: str) -> None:
        state = self.settings.state()
        changed = False

        generation_id = state.default_generation_model_id
        if generation_id is not None:
            generation_model = self.models.get(generation_id)
            if generation_model is not None and generation_model.provider_id == provider_id:
                state.default_generation_model_id = None
                changed = True

        embedding_id = state.default_embedding_model_id
        if embedding_id is not None:
            embedding_model = self.models.get(embedding_id)
            if embedding_model is not None and embedding_model.provider_id == provider_id:
                state.default_embedding_model_id = None
                changed = True

        if changed:
            state.updated_at = utc_now()

    def _clear_invalid_defaults_for_model(self, model: ModelProfileModel) -> None:
        state = self.settings.state()
        changed = False
        if state.default_generation_model_id == model.id and (
            not model.enabled or not model.can_generate
        ):
            state.default_generation_model_id = None
            changed = True
        if state.default_embedding_model_id == model.id and (
            not model.enabled or not model.can_embed
        ):
            state.default_embedding_model_id = None
            changed = True
        if changed:
            state.updated_at = utc_now()

    def _provider_read(self, provider: ModelProviderModel) -> ProviderRead:
        try:
            has_credential = self.runtime.credential_store.has(provider.id)
        except CredentialStoreError as error:
            raise ApiError(
                code="CREDENTIAL_STORE_UNAVAILABLE",
                message="The operating-system credential store is unavailable.",
                status_code=503,
            ) from error
        return ProviderRead(
            id=provider.id,
            name=provider.name,
            provider_type=cast(ProviderType, provider.provider_type),
            base_url=provider.base_url,
            timeout_seconds=provider.timeout_seconds,
            max_retries=provider.max_retries,
            requires_credential=provider.requires_credential,
            enabled=provider.enabled,
            has_credential=has_credential,
        )

    @staticmethod
    def _model_read(model: ModelProfileModel) -> ModelRead:
        return ModelRead(
            id=model.id,
            provider_id=model.provider_id,
            model_key=model.model_key,
            display_name=model.display_name,
            capabilities=ModelCapabilities(
                text_generation=model.can_generate,
                streaming=model.can_stream,
                embeddings=model.can_embed,
                tools=model.can_tools,
                structured_output=model.can_structured_output,
            ),
            enabled=model.enabled,
        )

    def _target_for_model(self, model_id: str, *, capability: str) -> ProviderTarget:
        model = self._require_usable_model(model_id)
        capability_map = {
            "generation": model.can_generate,
            "streaming": model.can_stream,
            "embedding": model.can_embed,
            "structured_output": model.can_generate and model.can_structured_output,
        }
        if capability not in capability_map:
            raise ValueError(f"unknown model capability: {capability}")
        if not capability_map[capability]:
            if capability == "structured_output":
                raise ApiError(
                    code="MODEL_STRUCTURED_OUTPUT_UNSUPPORTED",
                    message="The selected model does not support structured generation.",
                    status_code=409,
                )
            raise ApiError(
                code="MODEL_CAPABILITY_REQUIRED",
                message=f"The selected model does not support {capability}.",
                status_code=409,
            )
        provider = self._require_enabled_provider(model.provider_id)
        return self._target_for_provider(provider, model_key=model.model_key)

    def _target_for_provider(
        self,
        provider: ModelProviderModel,
        *,
        model_key: str,
    ) -> ProviderTarget:
        credential: str | None = None
        if provider.requires_credential:
            try:
                credential = self.runtime.credential_store.get(provider.id)
            except CredentialStoreError as error:
                raise ApiError(
                    code="CREDENTIAL_STORE_UNAVAILABLE",
                    message="The operating-system credential store is unavailable.",
                    status_code=503,
                ) from error
            if credential is None:
                raise ApiError(
                    code="MODEL_CREDENTIAL_MISSING",
                    message="This provider requires a credential before it can be used.",
                    status_code=409,
                )
        target = ProviderTarget(
            provider_id=provider.id,
            provider_type=cast(ProviderType, provider.provider_type),
            base_url=provider.base_url,
            timeout_seconds=provider.timeout_seconds,
            max_retries=provider.max_retries,
            model_key=model_key,
            credential=credential,
        )
        # Resolve an immutable target, then return the read connection BEFORE queueing
        # or awaiting slow provider I/O. Never commit caller-owned pending writes.
        if not (self.session.new or self.session.dirty or self.session.deleted):
            self.session.commit()
        return target

    def _require_provider(self, provider_id: str) -> ModelProviderModel:
        provider = self.providers.get(provider_id)
        if provider is None:
            raise ApiError(
                code="MODEL_PROVIDER_NOT_FOUND",
                message="Model provider does not exist.",
                status_code=404,
            )
        return provider

    def _require_enabled_provider(self, provider_id: str) -> ModelProviderModel:
        provider = self._require_provider(provider_id)
        if not provider.enabled:
            raise ApiError(
                code="MODEL_PROVIDER_DISABLED",
                message="Model provider is disabled.",
                status_code=409,
            )
        return provider

    def _require_model(self, model_id: str) -> ModelProfileModel:
        model = self.models.get(model_id)
        if model is None:
            raise ApiError(
                code="MODEL_NOT_REGISTERED",
                message="Model is not registered.",
                status_code=404,
            )
        return model

    def _require_usable_model(self, model_id: str) -> ModelProfileModel:
        model = self._require_model(model_id)
        if not model.enabled:
            raise ApiError(code="MODEL_DISABLED", message="Model is disabled.", status_code=409)
        return model

    def _commit_or_conflict(self, code: str, message: str) -> None:
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            raise ApiError(code=code, message=message, status_code=409) from error

    @staticmethod
    def _combined_usage(values: list[UsageRead]) -> UsageRead:
        def total(items: list[int | None]) -> int | None:
            known = [item for item in items if item is not None]
            return None if not known else sum(known)

        return UsageRead(
            input_tokens=total([value.input_tokens for value in values]),
            output_tokens=total([value.output_tokens for value in values]),
            total_tokens=total([value.total_tokens for value in values]),
        )

    @staticmethod
    def _api_error(error: ModelGatewayError) -> ApiError:
        status_code = 503
        if error.code == "MODEL_AUTH_FAILED":
            status_code = 401
        elif error.code == "MODEL_PAYMENT_REQUIRED":
            status_code = 402
        elif error.code in {"MODEL_NOT_FOUND", "MODEL_INVALID_REQUEST"}:
            status_code = 400
        elif error.code in {"MODEL_RATE_LIMITED", "MODEL_BUSY"}:
            status_code = 429
        elif error.code == "MODEL_TIMEOUT":
            status_code = 504

        details: dict[str, object] = {"retryable": error.retryable}
        if error.code == "MODEL_BUSY":
            details["retry_after_seconds"] = 1
        if error.provider_status is not None:
            details["provider_status"] = error.provider_status
        return ApiError(
            code=error.code,
            message=error.message,
            status_code=status_code,
            details=details,
        )

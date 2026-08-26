from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class ModelGatewayError(Exception):
    code: str
    message: str
    retryable: bool = False
    provider_status: int | None = None


def error_for_status(status_code: int) -> ModelGatewayError:
    if status_code in {401, 403}:
        return ModelGatewayError(
            code="MODEL_AUTH_FAILED",
            message="The model provider rejected the configured credential.",
            provider_status=status_code,
        )
    if status_code == 402:
        return ModelGatewayError(
            code="MODEL_PAYMENT_REQUIRED",
            message=(
                "The model provider requires additional balance or billing credit "
                "before this request can run."
            ),
            provider_status=status_code,
        )
    if status_code == 404:
        return ModelGatewayError(
            code="MODEL_NOT_FOUND",
            message="The requested provider resource or model was not found.",
            provider_status=status_code,
        )
    if status_code == 429:
        return ModelGatewayError(
            code="MODEL_RATE_LIMITED",
            message="The model provider rate-limited the request.",
            retryable=True,
            provider_status=status_code,
        )
    if status_code in {400, 409, 422}:
        return ModelGatewayError(
            code="MODEL_INVALID_REQUEST",
            message="The model provider rejected the request.",
            provider_status=status_code,
        )
    if 500 <= status_code <= 599:
        return ModelGatewayError(
            code="MODEL_UNAVAILABLE",
            message="The model provider is temporarily unavailable.",
            retryable=True,
            provider_status=status_code,
        )
    return ModelGatewayError(
        code="MODEL_PROVIDER_ERROR",
        message="The model provider returned an unexpected response.",
        provider_status=status_code,
    )

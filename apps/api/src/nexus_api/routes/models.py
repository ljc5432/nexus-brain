from __future__ import annotations

from fastapi import APIRouter, Response, status
from nexus_core.model_gateway.schemas import (
    CredentialStatusRead,
    ModelCreate,
    ModelList,
    ModelRead,
    ModelSettingsRead,
    ModelSettingsUpdate,
    ModelUpdate,
    ProviderConnectivityRead,
    ProviderCreate,
    ProviderCredentialUpdate,
    ProviderList,
    ProviderRead,
    ProviderUpdate,
)

from nexus_api.dependencies import ModelServiceDependency

router = APIRouter(prefix="/api/v1", tags=["models"])


@router.get("/model-providers", response_model=ProviderList)
def list_providers(service: ModelServiceDependency) -> ProviderList:
    return ProviderList(items=service.list_providers())


@router.post(
    "/model-providers",
    response_model=ProviderRead,
    status_code=status.HTTP_201_CREATED,
)
def create_provider(payload: ProviderCreate, service: ModelServiceDependency) -> ProviderRead:
    return service.create_provider(payload)


@router.get("/model-providers/{provider_id}", response_model=ProviderRead)
def get_provider(provider_id: str, service: ModelServiceDependency) -> ProviderRead:
    return service.get_provider(provider_id)


@router.patch("/model-providers/{provider_id}", response_model=ProviderRead)
def update_provider(
    provider_id: str,
    payload: ProviderUpdate,
    service: ModelServiceDependency,
) -> ProviderRead:
    return service.update_provider(provider_id, payload)


@router.delete(
    "/model-providers/{provider_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_provider(provider_id: str, service: ModelServiceDependency) -> Response:
    service.delete_provider(provider_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/model-providers/{provider_id}/credential", response_model=CredentialStatusRead)
def set_provider_credential(
    provider_id: str,
    payload: ProviderCredentialUpdate,
    service: ModelServiceDependency,
) -> CredentialStatusRead:
    # SecretStr prevents accidental repr/log exposure. Only the gateway receives the raw value.
    return service.set_credential(provider_id, payload.api_key.get_secret_value())


@router.delete("/model-providers/{provider_id}/credential", response_model=CredentialStatusRead)
def delete_provider_credential(
    provider_id: str,
    service: ModelServiceDependency,
) -> CredentialStatusRead:
    return service.delete_credential(provider_id)


@router.post("/model-providers/{provider_id}/test", response_model=ProviderConnectivityRead)
async def test_provider(
    provider_id: str,
    service: ModelServiceDependency,
) -> ProviderConnectivityRead:
    return await service.test_connectivity(provider_id)


@router.get("/models", response_model=ModelList)
def list_models(service: ModelServiceDependency, provider_id: str | None = None) -> ModelList:
    return ModelList(items=service.list_models(provider_id))


@router.post("/models", response_model=ModelRead, status_code=status.HTTP_201_CREATED)
def create_model(payload: ModelCreate, service: ModelServiceDependency) -> ModelRead:
    return service.create_model(payload)


@router.patch("/models/{model_id}", response_model=ModelRead)
def update_model(
    model_id: str,
    payload: ModelUpdate,
    service: ModelServiceDependency,
) -> ModelRead:
    return service.update_model(model_id, payload)


@router.delete("/models/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_model(model_id: str, service: ModelServiceDependency) -> Response:
    service.delete_model(model_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/model-settings", response_model=ModelSettingsRead)
def get_model_settings(service: ModelServiceDependency) -> ModelSettingsRead:
    return service.get_settings()


@router.put("/model-settings", response_model=ModelSettingsRead)
def update_model_settings(
    payload: ModelSettingsUpdate,
    service: ModelServiceDependency,
) -> ModelSettingsRead:
    return service.update_settings(payload)

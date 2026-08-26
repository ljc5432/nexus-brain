from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from nexus_core.knowledge.errors import IngestionError

_COLLECTION_SAFE = re.compile(r"[^a-zA-Z0-9_-]+")


@dataclass(frozen=True, slots=True)
class VectorPoint:
    id: str
    vector: list[float]
    payload: dict[str, str | int]


class VectorIndex(Protocol):
    async def ready(self) -> bool: ...

    async def ensure_collection(self, name: str, dimensions: int) -> None: ...

    async def upsert(self, name: str, points: list[VectorPoint]) -> None: ...

    async def delete_document(self, name: str, document_id: str) -> None: ...


class QdrantVectorIndex:
    """Minimal loopback REST adapter; Qdrant remains a rebuildable vector index."""

    def __init__(self, base_url: str, client: httpx.AsyncClient | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            timeout=30.0,
            # Qdrant is a Tauri-managed loopback sidecar. Environment/system proxies must never
            # intercept localhost traffic, otherwise Windows proxy settings can turn /readyz
            # into a proxy-generated 502 even while Qdrant itself is healthy.
            trust_env=False,
        )

    async def ready(self) -> bool:
        try:
            response = await self.client.get(f"{self.base_url}/readyz", timeout=2.0)
            return response.is_success
        except httpx.HTTPError:
            return False

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        if dimensions <= 0:
            raise IngestionError(
                code="EMBEDDING_DIMENSIONS_INVALID",
                message="The embedding provider returned an invalid vector dimension.",
            )
        response = await self._request("GET", f"/collections/{name}")
        if response.status_code == 200:
            payload = response.json()
            try:
                size = int(payload["result"]["config"]["params"]["vectors"]["size"])
            except (KeyError, TypeError, ValueError) as error:
                raise IngestionError(
                    code="VECTOR_INDEX_INVALID_RESPONSE",
                    message="Qdrant returned an unsupported collection configuration.",
                    retryable=True,
                ) from error
            if size != dimensions:
                raise IngestionError(
                    code="VECTOR_DIMENSION_MISMATCH",
                    message="The existing Qdrant collection uses a different embedding dimension.",
                )
            return
        if response.status_code != 404:
            self._raise_response(response)

        created = await self._request(
            "PUT",
            f"/collections/{name}",
            json={"vectors": {"size": dimensions, "distance": "Cosine"}},
        )
        if not created.is_success:
            self._raise_response(created)

    async def upsert(self, name: str, points: list[VectorPoint]) -> None:
        if not points:
            return
        response = await self._request(
            "PUT",
            f"/collections/{name}/points?wait=true",
            json={
                "points": [
                    {"id": point.id, "vector": point.vector, "payload": point.payload}
                    for point in points
                ]
            },
        )
        if not response.is_success:
            self._raise_response(response)

    async def delete_document(self, name: str, document_id: str) -> None:
        response = await self._request(
            "POST",
            f"/collections/{name}/points/delete?wait=true",
            json={
                "filter": {
                    "must": [
                        {"key": "document_id", "match": {"value": document_id}},
                    ]
                }
            },
        )
        if response.status_code == 404:
            return
        if not response.is_success:
            self._raise_response(response)

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: object | None = None,
    ) -> httpx.Response:
        try:
            return await self.client.request(method, f"{self.base_url}{path}", json=json)
        except (httpx.TimeoutException, httpx.NetworkError) as error:
            raise IngestionError(
                code="VECTOR_INDEX_UNAVAILABLE",
                message="The local vector index is temporarily unavailable.",
                retryable=True,
            ) from error

    @staticmethod
    def _raise_response(response: httpx.Response) -> None:
        retryable = response.status_code == 429 or response.status_code >= 500
        raise IngestionError(
            code="VECTOR_INDEX_UNAVAILABLE" if retryable else "VECTOR_INDEX_ERROR",
            message="The local vector index rejected the ingestion request.",
            retryable=retryable,
        )


def collection_name_for_model(model_id: str) -> str:
    cleaned = _COLLECTION_SAFE.sub("_", model_id).strip("_")[:48]
    if not cleaned:
        cleaned = "default"
    return f"nexus_chunks_{cleaned}"

from __future__ import annotations

import httpx

from nexus_core.model_gateway.credentials import CredentialStore, KeyringCredentialStore
from nexus_core.model_gateway.gateway import ModelGateway


class ModelGatewayRuntime:
    """Process-lifetime container for outbound connection pooling and secure credentials."""

    def __init__(
        self,
        *,
        credential_store: CredentialStore | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.credential_store = credential_store or KeyringCredentialStore()
        self.http_client = http_client or httpx.AsyncClient(
            follow_redirects=False,
            trust_env=True,
        )
        self.gateway = ModelGateway(self.http_client)

    async def close(self) -> None:
        # Ownership transfers to the runtime even for an injected test client, so process shutdown
        # never leaks connection pools.
        await self.http_client.aclose()

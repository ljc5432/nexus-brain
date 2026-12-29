from __future__ import annotations

from pathlib import Path

import httpx

from nexus_core.concurrency import ModelAdmission
from nexus_core.model_gateway.credentials import CredentialStore, KeyringCredentialStore
from nexus_core.model_gateway.gateway import ModelGateway


class ModelGatewayRuntime:
    """Process-lifetime container for outbound connection pooling and secure credentials."""

    def __init__(
        self,
        *,
        credential_store: CredentialStore | None = None,
        http_client: httpx.AsyncClient | None = None,
        concurrency_dir: Path | None = None,
        max_concurrency: int = 4,
        max_waiters: int = 16,
        queue_timeout: float = 2.0,
    ) -> None:
        self.credential_store = credential_store or KeyringCredentialStore()
        self.http_client = http_client or httpx.AsyncClient(
            follow_redirects=False,
            trust_env=True,
            limits=httpx.Limits(
                max_connections=max_concurrency, max_keepalive_connections=max_concurrency
            ),
        )
        admission = (
            ModelAdmission(
                concurrency_dir,
                capacity=max_concurrency,
                max_waiters=max_waiters,
                timeout=queue_timeout,
            )
            if concurrency_dir is not None
            else None
        )
        self.gateway = ModelGateway(self.http_client, admission=admission)

    async def close(self) -> None:
        # Ownership transfers to the runtime even for an injected test client, so process shutdown
        # never leaks connection pools.
        await self.http_client.aclose()

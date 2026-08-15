from __future__ import annotations

import secrets

from fastapi import Header, HTTPException, status

from nexus_core.config import Settings


def require_runtime_token(
    settings: Settings,
    supplied_token: str | None,
) -> None:
    """Validate the desktop-session token for internal lifecycle operations.

    Health endpoints stay unauthenticated so the supervisor can always determine whether a
    process is alive. Mutating lifecycle endpoints are protected by an ephemeral token.
    ``secrets.compare_digest`` avoids an obvious timing side channel.
    """

    expected = settings.runtime_token.get_secret_value() if settings.runtime_token else None
    invalid = (
        expected is None
        or supplied_token is None
        or not secrets.compare_digest(expected, supplied_token)
    )
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid runtime token.",
        )


def runtime_token_header(x_nexus_runtime_token: str | None = Header(default=None)) -> str | None:
    return x_nexus_runtime_token

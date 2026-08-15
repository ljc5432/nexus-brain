"""Compatibility re-export; shared middleware now lives in nexus_core."""

from nexus_core.http_middleware import RequestContextMiddleware

__all__ = ["RequestContextMiddleware"]

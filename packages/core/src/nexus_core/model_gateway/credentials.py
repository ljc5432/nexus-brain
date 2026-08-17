from __future__ import annotations

from importlib import import_module
from typing import Protocol, cast


class CredentialStoreError(RuntimeError):
    """Raised when the operating-system credential backend cannot complete an operation."""


class CredentialStore(Protocol):
    def set(self, provider_id: str, secret: str) -> None: ...

    def get(self, provider_id: str) -> str | None: ...

    def delete(self, provider_id: str) -> None: ...

    def has(self, provider_id: str) -> bool: ...


class _KeyringModule(Protocol):
    def set_password(self, service_name: str, username: str, password: str) -> None: ...

    def get_password(self, service_name: str, username: str) -> str | None: ...

    def delete_password(self, service_name: str, username: str) -> None: ...


class KeyringCredentialStore:
    """Store provider secrets in the OS credential backend, never in SQLite.

    Imports are intentionally lazy. That keeps unit tests with the in-memory store isolated from
    the host machine's credential backend and produces a controlled runtime error if a packaged
    build ever omits the keyring dependency.
    """

    def __init__(self, service_name: str = "Nexus-Brain:model-provider") -> None:
        self.service_name = service_name

    @staticmethod
    def _module() -> _KeyringModule:
        try:
            module = import_module("keyring")
        except ImportError as error:
            raise CredentialStoreError("OS credential store dependency is unavailable") from error
        return cast(_KeyringModule, module)

    def set(self, provider_id: str, secret: str) -> None:
        keyring = self._module()
        try:
            keyring.set_password(self.service_name, provider_id, secret)
        except Exception as error:
            # Backends expose several backend-specific exceptions. Nothing from the backend is
            # surfaced to the UI because those messages can contain environment details.
            raise CredentialStoreError("OS credential store is unavailable") from error

    def get(self, provider_id: str) -> str | None:
        keyring = self._module()
        try:
            value = keyring.get_password(self.service_name, provider_id)
        except Exception as error:
            raise CredentialStoreError("OS credential store is unavailable") from error
        return value if isinstance(value, str) else None

    def delete(self, provider_id: str) -> None:
        keyring = self._module()
        try:
            if keyring.get_password(self.service_name, provider_id) is None:
                return
            keyring.delete_password(self.service_name, provider_id)
        except Exception as error:
            raise CredentialStoreError("OS credential store is unavailable") from error

    def has(self, provider_id: str) -> bool:
        return self.get(provider_id) is not None


class MemoryCredentialStore:
    """Deterministic in-memory backend used by tests; never selected by production startup."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def set(self, provider_id: str, secret: str) -> None:
        self._values[provider_id] = secret

    def get(self, provider_id: str) -> str | None:
        return self._values.get(provider_id)

    def delete(self, provider_id: str) -> None:
        self._values.pop(provider_id, None)

    def has(self, provider_id: str) -> bool:
        return provider_id in self._values

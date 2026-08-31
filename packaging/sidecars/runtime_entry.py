from __future__ import annotations

import argparse
from collections.abc import Sequence
from contextlib import suppress
from uuid import uuid4


def run_credential_smoke() -> int:
    """Round-trip a disposable secret through the production credential backend."""

    from nexus_core.model_gateway.credentials import CredentialStoreError, KeyringCredentialStore

    store = KeyringCredentialStore(service_name="Nexus-Brain:packaged-credential-smoke")
    provider_id = f"smoke-{uuid4()}"
    secret = f"credential-smoke-{uuid4()}"

    try:
        store.set(provider_id, secret)
        if store.get(provider_id) != secret:
            print("credential round-trip mismatch")
            return 2
        if not store.has(provider_id):
            print("credential presence check failed")
            return 3
        store.delete(provider_id)
        if store.has(provider_id):
            print("credential cleanup check failed")
            return 4
    except CredentialStoreError:
        print("operating-system credential store unavailable")
        return 5
    finally:
        with suppress(CredentialStoreError):
            store.delete(provider_id)

    print("credential store smoke: PASS")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nexus-runtime")
    parser.add_argument(
        "service",
        choices=("api", "worker", "credential-smoke"),
    )
    args = parser.parse_args(argv)

    if args.service == "credential-smoke":
        return run_credential_smoke()

    if args.service == "api":
        from nexus_api.server import main as run_api

        run_api()
        return 0

    from nexus_worker.server import main as run_worker

    run_worker()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

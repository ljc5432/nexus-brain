"""Generated release identity. Do not edit directly.

Source of truth: release/version.json
Regenerate with: python scripts/sync_release_identity.py
"""

from __future__ import annotations

import os
from dataclasses import dataclass

PRODUCT_NAME = "Nexus Brain"
PRODUCT_VERSION = "1.0.0-rc.4"
RELEASE_CHANNEL = "rc"
SCHEMA_HEAD = "20261227_0016"
QDRANT_VERSION = "1.19.0"
RETRIEVAL_CONTRACT = "retrieval-eval-v2"
G10_DATASET_ID = "g10-release-candidate"
G10_DATASET_VERSION = "1.0.1"


@dataclass(frozen=True, slots=True)
class ReleaseIdentity:
    product_name: str
    version: str
    channel: str
    schema_head: str
    qdrant_version: str
    retrieval_contract: str
    g10_dataset_id: str
    g10_dataset_version: str
    git_commit: str
    build_time_utc: str


def current_release_identity() -> ReleaseIdentity:
    return ReleaseIdentity(
        product_name=PRODUCT_NAME,
        version=PRODUCT_VERSION,
        channel=RELEASE_CHANNEL,
        schema_head=SCHEMA_HEAD,
        qdrant_version=QDRANT_VERSION,
        retrieval_contract=RETRIEVAL_CONTRACT,
        g10_dataset_id=G10_DATASET_ID,
        g10_dataset_version=G10_DATASET_VERSION,
        git_commit=_build_value("NEXUS_BUILD_COMMIT"),
        build_time_utc=_build_value("NEXUS_BUILD_TIME_UTC"),
    )


def release_identity_payload() -> dict[str, str]:
    identity = current_release_identity()
    return {
        "product_name": identity.product_name,
        "version": identity.version,
        "channel": identity.channel,
        "schema_head": identity.schema_head,
        "qdrant_version": identity.qdrant_version,
        "retrieval_contract": identity.retrieval_contract,
        "g10_dataset_id": identity.g10_dataset_id,
        "g10_dataset_version": identity.g10_dataset_version,
        "git_commit": identity.git_commit,
        "build_time_utc": identity.build_time_utc,
    }


def _build_value(name: str) -> str:
    return os.environ.get(name, "dev").strip() or "dev"

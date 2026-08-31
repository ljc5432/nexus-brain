from __future__ import annotations

import json
from pathlib import Path

from nexus_core.release_identity import (
    G10_DATASET_ID,
    G10_DATASET_VERSION,
    PRODUCT_NAME,
    PRODUCT_VERSION,
    QDRANT_VERSION,
    RELEASE_CHANNEL,
    RETRIEVAL_CONTRACT,
    SCHEMA_HEAD,
    current_release_identity,
)

ROOT = Path(__file__).resolve().parents[2]
RELEASE_METADATA = ROOT / "release" / "version.json"


def test_release_identity_matches_release_metadata(monkeypatch) -> None:
    monkeypatch.delenv("NEXUS_BUILD_COMMIT", raising=False)
    monkeypatch.delenv("NEXUS_BUILD_TIME_UTC", raising=False)

    metadata = json.loads(RELEASE_METADATA.read_text(encoding="utf-8"))
    identity = current_release_identity()

    assert metadata["product_name"] == PRODUCT_NAME
    assert metadata["version"] == PRODUCT_VERSION
    assert metadata["channel"] == RELEASE_CHANNEL
    assert metadata["schema_head"] == SCHEMA_HEAD
    assert metadata["qdrant_version"] == QDRANT_VERSION
    assert metadata["retrieval_contract"] == RETRIEVAL_CONTRACT
    assert metadata["g10_dataset_id"] == G10_DATASET_ID
    assert metadata["g10_dataset_version"] == G10_DATASET_VERSION

    assert identity.product_name == PRODUCT_NAME
    assert identity.version == PRODUCT_VERSION
    assert identity.channel == RELEASE_CHANNEL
    assert identity.schema_head == SCHEMA_HEAD
    assert identity.qdrant_version == QDRANT_VERSION
    assert identity.retrieval_contract == RETRIEVAL_CONTRACT
    assert identity.g10_dataset_id == G10_DATASET_ID
    assert identity.g10_dataset_version == G10_DATASET_VERSION
    assert identity.git_commit == "dev"
    assert identity.build_time_utc == "dev"


def test_release_identity_accepts_build_provenance_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_BUILD_COMMIT", "abc1234")
    monkeypatch.setenv("NEXUS_BUILD_TIME_UTC", "2026-08-30T12:34:56Z")

    identity = current_release_identity()

    assert identity.git_commit == "abc1234"
    assert identity.build_time_utc == "2026-08-30T12:34:56Z"

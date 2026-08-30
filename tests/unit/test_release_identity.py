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


def test_release_identity_matches_s11_rc_contract() -> None:
    identity = current_release_identity()

    assert PRODUCT_NAME == "Nexus Brain"
    assert PRODUCT_VERSION == "1.0.0-rc.1"
    assert RELEASE_CHANNEL == "rc"
    assert SCHEMA_HEAD == "20260830_0015"
    assert QDRANT_VERSION == "1.19.0"
    assert RETRIEVAL_CONTRACT == "retrieval-eval-v2"
    assert G10_DATASET_ID == "g10-release-candidate"
    assert G10_DATASET_VERSION == "1.0.1"
    assert identity.git_commit == "dev"
    assert identity.build_time_utc == "dev"


def test_release_identity_accepts_build_provenance_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_BUILD_COMMIT", "abc1234")
    monkeypatch.setenv("NEXUS_BUILD_TIME_UTC", "2026-08-30T12:34:56Z")

    identity = current_release_identity()

    assert identity.git_commit == "abc1234"
    assert identity.build_time_utc == "2026-08-30T12:34:56Z"

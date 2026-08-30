from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare two persisted S10 evaluation runs.")
    parser.add_argument("--baseline-run-id", required=True)
    parser.add_argument("--candidate-run-id", required=True)
    return parser.parse_args()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    core_src = root / "packages" / "core" / "src"
    if str(core_src) not in sys.path:
        sys.path.insert(0, str(core_src))

    from nexus_core.config import get_settings
    from nexus_core.evaluation.compare import EvaluationComparator
    from nexus_core.storage import StorageRuntime

    args = _parse_args()
    paths = get_settings().app_paths()
    storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
    storage.initialize()
    try:
        comparison = EvaluationComparator(storage=storage).compare(
            args.baseline_run_id,
            args.candidate_run_id,
        )
    finally:
        storage.close()

    print(json.dumps(comparison.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

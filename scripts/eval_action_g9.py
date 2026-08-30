from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate one persisted ActionGraph run against an S9 G9 contract."
    )
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--case-id", required=True)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("evals/datasets/action_golden_v1_1.json"),
    )
    return parser.parse_args()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    core_src = root / "packages" / "core" / "src"
    if str(core_src) not in sys.path:
        sys.path.insert(0, str(core_src))

    from nexus_core.action.reliability import (
        GoldenActionEvaluator,
        load_golden_action_expectations,
    )
    from nexus_core.config import get_settings
    from nexus_core.storage import StorageRuntime

    args = _parse_args()
    expectations = {case.case_id: case for case in load_golden_action_expectations(args.dataset)}
    expectation = expectations.get(args.case_id)
    if expectation is None:
        raise SystemExit(f"Unknown G9 action case: {args.case_id}")

    paths = get_settings().app_paths()
    storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
    storage.initialize()
    try:
        result = GoldenActionEvaluator(storage=storage).evaluate(args.run_id, expectation)
    finally:
        storage.close()

    print(
        json.dumps(
            {
                "case_id": result.case_id,
                "run_id": result.run_id,
                "passed": result.passed,
                "violations": list(result.violations),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

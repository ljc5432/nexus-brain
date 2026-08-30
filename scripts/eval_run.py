from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one versioned Nexus S10 evaluation dataset.")
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--version")
    parser.add_argument("--bindings", type=Path)
    parser.add_argument("--label")
    parser.add_argument("--baseline-run-id")
    parser.add_argument("--strict-gate", action="store_true")
    return parser.parse_args()


def _code_revision(root: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


async def _run(root: Path, args: argparse.Namespace) -> object:
    from nexus_core.config import get_settings
    from nexus_core.evaluation import EvaluationService
    from nexus_core.evaluation.schemas import EvalRunCreate
    from nexus_core.model_gateway import ModelGatewayRuntime
    from nexus_core.storage import StorageRuntime

    raw_bindings: dict[str, object] = {}
    if args.bindings is not None:
        raw_bindings = json.loads(args.bindings.read_text(encoding="utf-8"))

    paths = get_settings().app_paths()
    storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
    storage.initialize()
    model_runtime = ModelGatewayRuntime()
    try:
        service = EvaluationService(
            storage=storage,
            model_runtime=model_runtime,
            repository_root=root,
        )
        return await service.run(
            EvalRunCreate.model_validate(
                {
                    "dataset_id": args.dataset_id,
                    "version": args.version,
                    "bindings": raw_bindings,
                    "label": args.label,
                    "baseline_run_id": args.baseline_run_id,
                    "code_revision": _code_revision(root),
                    "strict_gate": args.strict_gate,
                    "snapshot_config": {},
                }
            )
        )
    finally:
        await model_runtime.close()
        storage.close()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    core_src = root / "packages" / "core" / "src"
    if str(core_src) not in sys.path:
        sys.path.insert(0, str(core_src))

    args = _parse_args()
    result = asyncio.run(_run(root, args))
    payload = result.model_dump(mode="json")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["status"] != "failed" and payload["gate"]["status"] != "fail" else 1


if __name__ == "__main__":
    raise SystemExit(main())

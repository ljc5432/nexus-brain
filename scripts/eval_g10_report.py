from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render and enforce one persisted Final G10 run.")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    core_src = root / "packages" / "core" / "src"
    if str(core_src) not in sys.path:
        sys.path.insert(0, str(core_src))

    from nexus_core.config import get_settings
    from nexus_core.evaluation.repository import (
        EvalMetricResultRepository,
        EvalRunRepository,
        ReleaseGateRunRepository,
    )
    from nexus_core.evaluation.schemas import ReleaseGateDecision
    from nexus_core.storage import StorageRuntime

    args = parse_args()
    paths = get_settings().app_paths()
    storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
    storage.initialize()
    try:
        with storage.session() as session:
            run = EvalRunRepository(session).get(args.run_id)
            if run is None:
                print(f"Evaluation run not found: {args.run_id}", file=sys.stderr)
                return 2
            gate_row = ReleaseGateRunRepository(session).get_for_eval_run(args.run_id)
            if gate_row is None:
                print("Evaluation run has no persisted release gate.", file=sys.stderr)
                return 2
            gate = ReleaseGateDecision.model_validate(json.loads(gate_row.summary_json))
            metrics = EvalMetricResultRepository(session).list_for_run(
                args.run_id,
                scope="aggregate",
            )
    finally:
        storage.close()

    lines = [
        "# Nexus-Brain Final G10 Report",
        "",
        f"- Run: `{args.run_id}`",
        f"- Dataset: `{run.dataset_id}@{run.dataset_version}`",
        f"- Subject fingerprint: `{run.subject_fingerprint}`",
        f"- Strict gate: `{gate.strict}`",
        f"- Release gate: **{gate.status.upper()}**",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
    ]
    lines.extend(f"| {item.metric_key} | {item.value:.6g} |" for item in metrics)
    lines.extend(
        [
            "",
            "## Gate rules",
            "",
            "| Rule | Observed | Required | Result |",
            "| --- | ---: | --- | --- |",
        ]
    )
    for rule in gate.rules:
        observed = "missing" if rule.observed is None else f"{rule.observed:.6g}"
        result = "MISSING" if rule.passed is None else ("PASS" if rule.passed else "FAIL")
        hard = "HARD · " if rule.hard_gate else ""
        lines.append(
            f"| {hard}{rule.metric_key} | {observed} | "
            f"{rule.operator} {rule.threshold:.6g} | {result} |"
        )
    if gate.violations:
        lines.extend(["", "## Violations", ""])
        lines.extend(f"- {item}" for item in gate.violations)
    report = "\n".join(lines) + "\n"
    print(report)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    return 0 if gate.strict and gate.status == "pass" and not gate.violations else 1


if __name__ == "__main__":
    raise SystemExit(main())

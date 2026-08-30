from __future__ import annotations

import argparse
import json
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build runtime bindings for Final G10 acceptance.")
    parser.add_argument("--retrieval-benchmark", required=True)
    parser.add_argument("--research-run-id", required=True)
    parser.add_argument("--write-run-id", required=True)
    parser.add_argument("--reject-run-id", required=True)
    parser.add_argument("--edit-run-id", required=True)
    parser.add_argument("--resume-run-id", required=True)
    parser.add_argument("--cancel-run-id", required=True)
    parser.add_argument("--output", type=Path, default=Path("g10-bindings.json"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    action_run_ids = [
        args.write_run_id,
        args.reject_run_id,
        args.edit_run_id,
        args.resume_run_id,
        args.cancel_run_id,
    ]
    bindings = {
        "retrieval_benchmark": {"payload": {"benchmark_path": args.retrieval_benchmark}},
        "research_citations": {"source_run_id": args.research_run_id},
        "research_semantic_quality": {"source_run_id": args.research_run_id},
        "action_write_approval": {"source_run_id": args.write_run_id},
        "action_reject_replan": {"source_run_id": args.reject_run_id},
        "action_edit_approve": {"source_run_id": args.edit_run_id},
        "action_resume_idempotency": {"source_run_id": args.resume_run_id},
        "action_cancel_strict": {"source_run_id": args.cancel_run_id},
        "action_release_metrics": {
            "payload": {
                "run_ids": action_run_ids,
                "resume_run_id": args.resume_run_id,
            }
        },
    }
    args.output.write_text(
        json.dumps(bindings, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

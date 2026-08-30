from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the G10 retrieval benchmark with an explicit evaluation horizon. "
            "The historical fixture top_k remains unchanged."
        )
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path("tests/fixtures/retrieval/golden_queries_test_B.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("tests/evals/g10_retrieval_current.json"),
    )
    parser.add_argument("--evaluation-top-k", type=int, default=10)
    return parser.parse_args()


async def _run(root: Path, args: argparse.Namespace) -> object:
    from nexus_core.config import get_settings
    from nexus_core.knowledge.vector_index import QdrantVectorIndex
    from nexus_core.model_gateway import ModelGatewayRuntime
    from nexus_core.retrieval.schemas import RetrievalBenchmarkRequest
    from nexus_core.retrieval.service import ModelGatewayQueryEmbedder, RetrievalService
    from nexus_core.storage import StorageRuntime

    payload = json.loads(args.fixture.read_text(encoding="utf-8"))
    fixture_top_k = int(payload.get("top_k", 5))
    payload["evaluation_top_k"] = args.evaluation_top_k
    request = RetrievalBenchmarkRequest.model_validate(payload)

    qdrant_url = os.environ.get("NEXUS_QDRANT_URL")
    if not qdrant_url:
        raise RuntimeError("NEXUS_QDRANT_URL must point to the running Qdrant instance")

    paths = get_settings().app_paths()
    storage = StorageRuntime(paths.database_dir / "nexus-brain.db")
    storage.initialize()
    runtime = ModelGatewayRuntime()
    vector_index = QdrantVectorIndex(qdrant_url)
    try:
        with storage.session() as session:
            service = RetrievalService(
                session,
                embedder=ModelGatewayQueryEmbedder(session, runtime),
                vector_index=vector_index,
            )
            result = await service.benchmark(request)
    finally:
        await vector_index.close()
        await runtime.close()
        storage.close()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(result.model_dump_json(indent=2), encoding="utf-8")

    print("fixture top_k =", fixture_top_k)
    print("G10 evaluation top_k =", args.evaluation_top_k)
    print("\n=== G10 RETRIEVAL CONTRACT V2 ===")
    print(result.summary.model_dump_json(indent=2))
    print("\nartifact =", args.output.resolve())
    return result


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    core_src = root / "packages" / "core" / "src"
    if str(core_src) not in sys.path:
        sys.path.insert(0, str(core_src))

    args = _parse_args()
    if args.evaluation_top_k < 10:
        raise SystemExit("G10 requires --evaluation-top-k >= 10")

    result = asyncio.run(_run(root, args))
    summary = result.summary
    passed = (
        summary.recall_at_5 >= 0.85 and summary.mrr_at_10 is not None and summary.mrr_at_10 >= 0.70
    )
    print("\nG10 retrieval gate =", "PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

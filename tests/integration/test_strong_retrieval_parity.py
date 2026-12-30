"""Read-only, no-network replay of the ten frozen Cplus retrieval traces.

Set NEXUS_FROZEN_CPLUS_DIR to an existing understanding-v1 variant directory when
running outside the original workspace. Historical artifacts are optional test data;
they are never modified. This checks migration parity, not answer quality or a new
live retrieval run.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from pathlib import Path

import pytest
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.retrieval.schemas import RetrievalRequest, RetrievalResponse
from nexus_core.retrieval.strong import StrongRetrievalService
from nexus_core.retrieval.strong_schemas import StrongRetrievalRequest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


def _history_root() -> Path:
    configured = os.environ.get("NEXUS_FROZEN_CPLUS_DIR")
    if configured:
        return Path(configured)
    return (
        Path(__file__).resolve().parents[3]
        / "评估"
        / "研究探索评测"
        / "local"
        / "pilot"
        / "variants"
        / "understanding-v1"
    )


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("task_id", [f"U{index:02}" for index in range(1, 11)])
def test_frozen_cplus_query_fusion_and_selected_source_parity(task_id: str) -> None:
    root = _history_root()
    if not (root / "results.jsonl").is_file():
        pytest.skip("Frozen Cplus artifacts were not provided")
    records = [
        json.loads(line)
        for line in (root / "results.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    matches = [row for row in records if row["task_id"] == task_id and row["arm"] == "Cplus"]
    assert len(matches) == 1, "The replay requires one frozen Cplus trace per task"
    output = root / "outputs" / Path(matches[0]["output_directory"]).name
    responses = [RetrievalResponse.model_validate(row) for row in _read(output / "retrieval.json")]
    queries = _read(output / "queries.json")["queries"]
    legacy_sources = _read(output / "sources.json")
    database = root / "pilot.db"
    uri = f"file:{database.as_posix()}?mode=ro"
    engine = create_engine("sqlite+pysqlite://", creator=lambda: sqlite3.connect(uri, uri=True))

    class ReplayRetriever:
        calls = 0

        async def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
            assert request.query == queries[self.calls]
            assert (request.top_k, request.dense_limit, request.lexical_limit) == (16, 40, 40)
            response = responses[self.calls].model_copy(deep=True)
            self.calls += 1
            return response

    async def forbidden_rewrite(*args) -> None:
        raise AssertionError("Historical replay must not generate new queries")

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        replay = ReplayRetriever()
        try:
            with Session(engine) as session:
                result = await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                    retrieval_service=replay,
                    before_rewrite=forbidden_rewrite,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id=responses[0].workspace_id,
                        query=queries[0],
                        queries=queries[1:],
                    )
                )
            assert replay.calls == len(queries)
            assert result.trace["queries"] == queries
            assert result.trace["fusion"] == _read(output / "fusion.json")
            selected = [source.hit.chunk_id for source in result.sources]
            legacy_selected = [source["chunk_id"] for source in legacy_sources]
            print(
                f"{task_id}: queries={len(queries)} fusion={len(result.trace['fusion'])} "
                f"selected={len(selected)}/{len(legacy_selected)} "
                f"selection_equal={selected == legacy_selected}"
            )
            assert selected == legacy_selected
            for source, legacy in zip(result.sources, legacy_sources, strict=True):
                assert source.hit.text == legacy["text"]
                assert source.hit.pages == legacy["pages"]
                assert source.hit.element_ids == legacy["element_ids"]
        finally:
            await runtime.close()

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()

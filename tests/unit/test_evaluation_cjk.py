from pathlib import Path

from nexus_core.evaluation.cjk import CjkChannelEvidence, cjk_channel_observations
from nexus_core.evaluation.datasets import EvalDatasetRegistry
from nexus_core.retrieval.lexical import build_fts_query


def test_cjk_golden_dataset_contracts_build_expected_fts_terms() -> None:
    root = Path(__file__).resolve().parents[2]
    dataset = EvalDatasetRegistry(root / "evals" / "datasets").get(
        "cjk-retrieval-golden",
        version="1.0.0",
    )
    assert len(dataset.cases) == 6
    for case in dataset.cases:
        query = str(case.input["query"])
        expression = build_fts_query(query)
        assert expression is not None
        for expected in case.expected["fts_terms"]:
            assert str(expected) in expression


def test_cjk_channel_metrics_separate_dense_lexical_and_fusion() -> None:
    metrics = cjk_channel_observations(
        CjkChannelEvidence(
            dense_hit=True,
            lexical_hit=True,
            fused_rank=1,
            best_single_channel_rank=3,
        )
    )
    values = {metric.key: metric.value for metric in metrics}
    assert values["cjk_dense_hit_rate"] == 1.0
    assert values["cjk_lexical_hit_rate"] == 1.0
    assert values["cjk_dual_channel_hit_rate"] == 1.0
    assert values["cjk_fused_rank_improvement"] == 2.0

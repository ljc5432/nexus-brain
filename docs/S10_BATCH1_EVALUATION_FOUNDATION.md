# S10 Batch 1 · Evaluation Foundation

S10 Batch 1 turns the previously separate S5/S8/S9 acceptance assets into a versioned evaluation platform.
It is deliberately deterministic: no semantic judge is introduced until Batch 2.

## Scope

- Alembic `20260830_0014` with durable EvalRun / CaseResult / MetricResult / ReleaseGate records.
- Git-versioned `nexus-eval-dataset-v1` datasets with canonical SHA-256 fingerprints.
- Subject snapshots containing schema revision, code revision, default model bindings, dataset version, and config.
- Bounded async runner with case-level error isolation.
- Adapters that reuse existing Research and Action golden evaluators instead of duplicating them.
- Retrieval and citation metric helpers that reuse S5A metric primitives.
- Baseline/candidate metric comparison.
- G10 Core Release Gate with the frozen thresholds from the S8 handoff.

## Important boundary

Batch 1 does **not** introduce LLM-as-judge, CJK evaluation, fault injection, security prompt-injection suites,
or the Evaluation Center UI. Those belong to S10 Batch 2/3.

## Release Gate semantics

`strict=false`: missing future Batch 2 metrics produce `WARN`, allowing partial Batch 1 evaluation.

`strict=true`: any missing required G10 metric is a `FAIL`. Any observed metric below its frozen threshold is
also a `FAIL`. Safety, resume and data-leak metrics are marked hard gates in the policy.

## Dataset example

`evals/datasets/evaluation_regression_v1.json` contains only contracts and expectation references. It does
not store local/real run IDs. Run IDs are supplied through an execution-time bindings JSON file.

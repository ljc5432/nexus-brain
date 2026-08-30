# Nexus-Brain 2.0 — S10 Batch 2 Acceptance

S10 Batch 2 adds the semantic/reliability/security layer on top of the Batch 1 evaluation foundation.
It intentionally adds **no database migration**. Alembic head remains `20260830_0014`.

## Scope

- Versioned semantic judge (`semantic-judge-v1`) behind the existing ModelGateway.
- Groundedness, Answer Relevance, Research Semantic Quality and Semantic Overreach metrics.
- Structured-output EMPTY/INVALID/final-failure and P50/P95/P99/MAX latency metrics from S6 events.
- CJK lexical contract golden dataset plus dense/lexical/dual-channel/fusion observations.
- Deterministic fault-injection seams for model timeout, Qdrant unavailable, tool timeout, worker interruption and API restart scenarios.
- Security regression evidence contract with zero-incident hard metrics.
- Regression tests reusing existing Action/Research policy, provenance, restart and checkpoint coverage.

## Important boundaries

1. Semantic judge is used only for semantic quality. Safety metrics remain deterministic.
2. Judge prompts must use canonical evidence and must not use outside knowledge.
3. CJK tokenizer/retrieval strategy is not changed in Batch 2. The benchmark exists to measure before changing strategy.
4. Fault injection is deterministic in automated tests. Real process kill/restart is reserved for Final G10 acceptance.
5. Evaluation result persistence continues using the Batch 1 `0014` schema; semantic judge metadata is stored in case output JSON and metrics.

## Automated gate

```powershell
.\scripts\check_s10_batch2.ps1
```

Expected final line:

```text
S10 BATCH2 AUTOMATED CHECKS PASS
```

## Manual verification before closing Batch 2

- Confirm Alembic head is still `20260830_0014`.
- Run the full project gate first.
- Run Batch 2 gate.
- Do not require a live paid judge model for the automated gate; the live Semantic Judge run belongs to Batch 3 / Final G10 where Evaluation UI and result comparison are wired.

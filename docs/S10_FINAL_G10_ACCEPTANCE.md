# Nexus-Brain 2.0 — S10 Final G10 Acceptance

This increment combines the planned S10 product-closure Batch 3 with Final G10 acceptance. It does not add new agent capabilities. It exposes the existing S10 evaluation platform through API/Desktop UI and closes the feedback-to-eval loop.

## Schema

A narrow migration `20260830_0015` adds only `feedback_candidates`. Batch 1's `0014` intentionally did not include durable feedback review state, but NB2-FB-01 requires human-reviewed feedback before an EvalCase can be confirmed. No existing evaluation table is changed.

Expected Alembic head after applying this increment:

`20260830_0015`

## Final G10 release dataset

`evals/datasets/g10_release_candidate_v1.json` is the strict release-candidate dataset. It consumes real evidence only:

- S5 retrieval benchmark artifact (`retrieval_benchmark_file`)
- persisted ResearchGraph citation validation (`research_citation_metrics`)
- persisted ResearchGraph report + canonical evidence through the configured semantic judge (`research_semantic_judge`)
- persisted G9 Action runs (`action_golden`)
- persisted ToolCall / Approval ledgers and Action reliability inspector (`action_release_metrics`)

Runtime source IDs and local benchmark paths are supplied through bindings and are not committed to Git.

## Automated gate

Run the normal project gate first:

```powershell
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
.\scripts\check.ps1
```

Then run:

```powershell
.\scripts\check_g10.ps1
```

The G10 script covers the Evaluation API, feedback review flow, release adapters, semantic/reliability/security regressions, storage migration, and full Nexus regression.

## Real Desktop acceptance

Use the same real AppData database used for G8/G9 acceptance:

```powershell
$env:NEXUS_DATA_DIR = "$env:APPDATA\com.nexusbrain.desktop"
corepack pnpm --dir apps/desktop run dev
```

Open **Evaluation**. The page must show real persisted datasets/runs only; it must not show fabricated placeholder metrics.

### Build bindings

Use the real G9 run IDs already accepted in Desktop plus a real S5 retrieval benchmark artifact:

```powershell
python .\scripts\build_g10_bindings.py `
  --retrieval-benchmark "tests/evals/g5a_benchmark_result_test_B.json" `
  --research-run-id "<FULL_RESEARCH_RUN_ID>" `
  --write-run-id "<WRITE_RUN_ID>" `
  --reject-run-id "<REJECT_RUN_ID>" `
  --edit-run-id "<EDIT_RUN_ID>" `
  --resume-run-id "<RESUME_RUN_ID>" `
  --cancel-run-id "<CANCEL_RUN_ID>" `
  --output .\g10-bindings.json
```

For a true release candidate, prefer a freshly generated retrieval benchmark artifact from the current candidate rather than an old historical result.

### Run strict G10

CLI:

```powershell
python .\scripts\eval_run.py `
  --dataset-id g10-release-candidate `
  --version 1.0.0 `
  --bindings .\g10-bindings.json `
  --label "S10 Final G10" `
  --strict-gate
```

Or paste the same bindings JSON into the Evaluation UI, select `Final G10 release candidate`, enable **Strict G10 gate**, and run it there.

The configured default generation model must support structured output because the research semantic-quality case uses the real ModelGateway semantic judge.

### Final report

After the run completes:

```powershell
.\scripts\check_g10.ps1 -RunId "<G10_EVAL_RUN_ID>"
```

or:

```powershell
python .\scripts\eval_g10_report.py `
  --run-id "<G10_EVAL_RUN_ID>" `
  --output .\g10-final-report.md
```

A Final G10 PASS requires a strict release gate with no missing rule and no violation.

## UI acceptance

Verify:

1. **Overview** shows the persisted release-gate state (`PASS`, `WARN`, or `FAIL`).
2. **Metrics** show only persisted aggregate metrics.
3. **G10 rules** distinguish hard safety rules from quality rules.
4. **Cases** show pass/fail/error and real case violations.
5. Cases bound to Research/Action source runs can open S6 Diagnostics using the source run ID.
6. **Compare** only compares runs from the exact same dataset fingerprint.
7. **Feedback → Eval** records feedback as `pending`; it does not affect metrics until a human confirms a concrete EvalCase.
8. A rejected feedback candidate never becomes a confirmed EvalCase.

## Important expected behavior

The historical `tests/evals/g5a_benchmark_result_test_B.json` currently records Recall@5 `0.90` but MRR `0.6222`. The frozen G10 MRR requirement is `>= 0.70`. Therefore, using that old artifact in a strict Final G10 run is expected to produce **FAIL** on MRR. This is intentional: the release gate must reveal a real regression/quality gap rather than fabricate a passing metric.

If the current retrieval implementation now performs better, rerun the S5 benchmark against the current candidate and bind that new real benchmark artifact. If MRR remains below `0.70`, G10 stays open and retrieval quality must be improved before S10 can be closed.

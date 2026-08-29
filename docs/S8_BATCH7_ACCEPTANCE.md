# S8 Batch 7 Acceptance

Batch 7 closes `NB2-RSCH-08`: Research API/UI plus Citation → existing Source Viewer integration.
It does not change planning, retrieval, evidence normalization/deduplication, ledger, synthesis, citation validation, or ResearchGraph durability semantics.

## Implemented surface

- Thin FastAPI Research routes for create/list/read/detail/report and Pause/Resume/Cancel.
- Workspace-scoped run visibility; foreign-workspace run IDs resolve as `RESEARCH_RUN_NOT_FOUND`.
- Aggregated Research detail read model exposing persisted steps, sub-questions, retrieval traces, canonical evidence, links, claims, and report.
- Desktop Research view with durable status/current step, scope, retrieval tasks, trace metrics, evidence ledger, claim classifications, report, and control actions.
- `[S#]` report citations resolve from persisted `citation_validation_json` and open the existing `DocumentInspector` at the validated document/chunk, while surfacing page/element provenance.
- Research run → S6 Diagnostics focus by `run_id`/`operation_id`; no second trace system.
- Deterministic structured-output fallback and provider/run failure state are visible rather than swallowed.

## Apply gate

Run in this exact order after overlaying the package:

```powershell
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
.\scripts\check.ps1
```

No migration is introduced by Batch 7. Alembic head must remain `20260829_0012`.

## Batch 7 manual Desktop E2E

1. Use the real Desktop data root: `$env:NEXUS_DATA_DIR = "$env:APPDATA\com.nexusbrain.desktop"`.
2. Start Desktop and confirm the top navigation contains `Research`.
3. Select a Workspace with ready documents and configured generation/embedding models. The default generation model must have structured output enabled.
4. Start a complex Research query.
5. Verify UI progression through durable states and that sub-questions expose distinct `retrieval_query` values and persisted retrieval traces.
6. Verify canonical Evidence items and Claim classifications appear without Personal Memory/Thread Summary provenance.
7. At `report.ready`, verify citation validation shows `workspace-citation-v1 · passed`.
8. Click several `[S#]` markers in the report. Each must open the existing Document Inspector on the validated document/chunk and show citation page/element context when available.
9. Use `Open Diagnostics`; the S6 page must focus events correlated to the selected Research run.
10. Run separate Pause → Resume and Cancel scenarios from the Research UI and verify persisted backend status matches Batch 6 semantics.

## Final G8 after Batch 7

After Batch 7 E2E passes, run Golden Research plus S4.5-S7 regression and close G8 only if citation/source-viewer, control, workspace isolation, no-memory-as-evidence, restart durability, and regression gates all remain green.

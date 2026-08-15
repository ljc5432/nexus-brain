# S0-S2 Engineering Acceptance Record

This is the single engineering acceptance file for foundation/runtime/storage phases. Do not create
per-fix documents; ordinary corrections are folded into canonical code and this record.

## S0 · G0 Foundation — PASS

- [x] Python 3.12 project-local `.venv`
- [x] pip dependency isolation/check
- [x] Ruff lint/format
- [x] mypy strict
- [x] pytest baseline
- [x] repository hygiene
- [x] secret scan
- [x] Vue/TypeScript/Pinia/Vite build
- [x] Rust stable MSVC / Cargo / Tauri shell
- [x] browser and desktop shell smoke tests

## S1 · G1 Desktop Runtime — PASS

- [x] API/Worker/Qdrant are supervised by one Tauri entry point
- [x] dynamic loopback ports + readiness contracts
- [x] protected API/Worker graceful shutdown
- [x] Qdrant persistent application-data directory
- [x] single-instance behavior
- [x] closing desktop terminates child PIDs
- [x] first-run runtime check
- [x] G1 automated and manual gates completed

## S2 · Storage / Workspace

### NB2-STO-01 · SQLite Storage Foundation

- [ ] database path is `<app-data>/database/nexus-brain.db`
- [ ] `PRAGMA journal_mode = WAL`
- [ ] `PRAGMA foreign_keys = ON`
- [ ] bounded SQLite busy timeout
- [ ] API readiness includes database readiness

### NB2-STO-02 · Alembic Schema / Migration

- [ ] initial revision `20260815_0001` applies automatically
- [ ] repeated startup is migration-idempotent
- [ ] schema contains only S2-owned `workspaces` + `app_state`
- [ ] migration failure prevents API readiness

### NB2-STO-03 · Workspace Domain

- [ ] create/list/get/update pass
- [ ] archive is soft; no public hard-delete endpoint
- [ ] active workspace names are duplicate-protected after normalization
- [ ] archived workspace name may be reused
- [ ] unknown/archived workspace operations use stable API error codes

### NB2-STO-04 · Workspace Context

- [ ] first workspace becomes active automatically
- [ ] active workspace can be changed explicitly
- [ ] active selection survives API/desktop restart
- [ ] archiving active workspace selects another active workspace or clears context

### NB2-STO-05 · Desktop Workspace UI

- [ ] Workspace list and active Workspace render in Tauri
- [ ] create/select/rename/archive flow works through the local API bridge
- [ ] Storage status displays WAL/foreign-keys/migration state
- [ ] S1 runtime diagnostics remain available without becoming the main product UI

## G2 · Persistent Workspace Gate

Automated:

```powershell
.\scripts\check.ps1
```

Manual:

```powershell
corepack pnpm --dir apps/desktop run dev
```

G2 is PASS only when workspaces and active selection survive a full desktop close/relaunch, the
SQLite status remains healthy, and the S1 child-process shutdown guarantees still hold.

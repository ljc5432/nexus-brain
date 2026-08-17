# S0-S3 Engineering Acceptance Record

This is the single engineering acceptance file for foundation/runtime/storage/model-gateway phases.
Do not create per-fix documents; ordinary corrections are folded into canonical code and this record.

## S0 · G0 Foundation — PASS

- [x] Python 3.12 project-local `.venv`
- [x] pip dependency isolation/check
- [x] Ruff lint/format
- [x] mypy strict
- [x] pytest baseline
- [x] repository hygiene + secret scan
- [x] Vue/TypeScript/Pinia/Vite build
- [x] Rust stable MSVC / Cargo / Tauri shell
- [x] browser and desktop shell smoke tests

## S1 · G1 Desktop Runtime — PASS

- [x] API/Worker/Qdrant supervised by one Tauri entry point
- [x] dynamic loopback ports + readiness contracts
- [x] protected graceful shutdown + forced cleanup fallback
- [x] Qdrant persistent application-data directory
- [x] single-instance behavior
- [x] closing desktop terminates child PIDs
- [x] first-run runtime check
- [x] G1 automated and manual gates completed

## S2 · G2 Persistent Workspace — PASS

- [x] SQLite stored under application data
- [x] WAL / foreign keys / busy timeout
- [x] Alembic revision `20260815_0001`
- [x] migration idempotency + readiness dependency
- [x] Workspace create/list/get/update/archive
- [x] active-name duplicate protection
- [x] persistent active Workspace Context
- [x] full desktop close/relaunch persistence
- [x] Tauri local API bridge
- [x] G2 automated and manual gates completed

## S3 · Model Gateway

### NB2-MDL-01 · Provider Configuration Domain

- [ ] provider create/get/list/update
- [ ] provider enable/disable
- [ ] remote base URLs require HTTPS; loopback HTTP remains available for local endpoints
- [ ] provider settings survive desktop restart

### NB2-MDL-02 · Secure Credential Store

- [ ] production credentials use the OS credential backend
- [ ] API keys are absent from SQLite and `.env`
- [ ] API responses expose only `has_credential`
- [ ] Vue clears plaintext credential input immediately after submission
- [ ] secrets remain absent from runtime metadata, logs and Git

### NB2-MDL-03 · Model Registry / Capabilities

- [ ] model registration is provider-scoped and duplicate-protected
- [ ] generation / streaming / embedding / tools / structured-output capabilities are explicit
- [ ] default generation and embedding bindings persist
- [ ] disabled provider/model cannot be used as a new default binding

### NB2-MDL-04 · Provider-neutral Model Gateway

- [ ] OpenAI Responses generation is normalized to Nexus DTOs
- [ ] OpenAI-compatible Chat Completions generation is normalized
- [ ] embeddings are normalized and preserve input order
- [ ] provider SDK/HTTP response shapes do not escape the gateway boundary

### NB2-MDL-05 · Reliability Layer

- [ ] retry only applies to retryable network / 429 / 5xx failures
- [ ] authentication/invalid-request failures do not retry
- [ ] timeout/rate-limit/auth/not-found/provider failures use stable Nexus error codes
- [ ] streaming failures produce normalized error events without duplicate replay

### NB2-MDL-06 · Provider Connectivity

- [ ] connection test validates credential/reachability and discovers model IDs
- [ ] connection failure never returns the credential

### NB2-MDL-07 · Desktop Model Settings UI

- [ ] add/select provider
- [ ] secure credential set/remove
- [ ] test connection
- [ ] register model capabilities
- [ ] configure default model bindings
- [ ] normal generation smoke test
- [ ] incremental streaming smoke test

## G3 · Model Gateway Gate

Automated:

```powershell
.\scripts\check.ps1
```

Manual:

```powershell
corepack pnpm --dir apps/desktop run dev
```

G3 is PASS only when provider/model/default configuration survives a full desktop restart, a real
configured provider passes generation + incremental streaming (and embeddings when supported), model
credentials never enter SQLite/logs/API responses/Git, S2 Workspace persistence still passes, and S1
child-process cleanup still passes.

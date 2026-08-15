# S0-S1 Engineering Acceptance Record

This is the single engineering acceptance file for the foundation/runtime phases. Do not create
per-fix documents; corrections are folded into the canonical code and this record.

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

## S1 · Desktop Runtime

### NB2-DESK-01 · FastAPI sidecar

- [ ] `/health/live` = 200
- [ ] `/health/ready` = 200 after lifespan initialization
- [ ] `/version` returns API version + Python version
- [ ] Tauri starts API without a separate developer terminal

### NB2-DESK-02 · Runtime supervisor

- [ ] API/Worker ports are dynamic loopback ports
- [ ] stdout/stderr are captured in bounded runtime logs
- [ ] second app launch focuses the first instance
- [ ] API/Worker receive protected graceful shutdown request
- [ ] closing app terminates all child PIDs

### NB2-DESK-03 · Qdrant manager

- [ ] development binary pinned to Qdrant 1.19.0
- [ ] Qdrant binds to `127.0.0.1` with dynamic HTTP/gRPC ports
- [ ] `/readyz` passes
- [ ] storage directory is `<app-data>/vector/qdrant`, never `%TEMP%`
- [ ] restart reuses the same data directory

### NB2-DESK-04 · Worker lifecycle

- [ ] Worker runs as an independent process
- [ ] Worker `/health/live`, `/health/ready`, `/version` pass
- [ ] Worker shutdown is independent from API code path

> Durable Job persistence is **not** implemented in S1. It is accepted only after the formal SQLite
> storage/job schema exists in S2/S4. This avoids a disposable temporary queue.

### NB2-DESK-05 · First-run runtime wizard

- [ ] new app data directory shows first-run runtime check
- [ ] wizard cannot complete until API/Qdrant/Worker are all ready
- [ ] completion marker is persisted under app config directory
- [ ] Provider configuration is explicitly deferred to S3 (no mock Provider state)

## G1 · Desktop Boot Gate

Automated:

```powershell
.\scripts\check.ps1
```

Manual:

```powershell
corepack pnpm --dir apps/desktop run dev
```

G1 is PASS only when one Tauri entry point starts/observes/stops API + Qdrant + Worker and repeated
launch/close tests leave no child processes behind.

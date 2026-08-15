# Nexus-Brain 2.0

Local-first AI Knowledge & Action Agent Workspace.

The repository is a clean-room rewrite. S0 established the engineering baseline; S1 adds a
Tauri-managed desktop runtime so the product can boot from one window instead of three terminals.

## Current phase: S1 Desktop Runtime

Tauri supervises three loopback-only processes:

```text
Nexus Brain (Tauri)
├─ FastAPI API     dynamic 127.0.0.1 port
├─ Local Worker    dynamic 127.0.0.1 port
└─ Qdrant          dynamic HTTP + gRPC ports
```

The application data directory is resolved by Tauri and injected into every child process. Qdrant
stores data under `<app-data>/vector/qdrant`; no service writes durable data into the repository or
`%TEMP%`.

### Why the Worker is still small in S1

S1 proves **process isolation + health + shutdown** only. The SQLite durable Job queue is introduced
with the formal storage layer in S2/S4. We intentionally do not create a temporary queue implementation
just to satisfy an early milestone.

## Development prerequisites

- Python 3.12 project virtual environment: `.venv`
- Node.js + Corepack; project pins pnpm 10.32.0
- Rust stable MSVC + Visual Studio C++ Build Tools
- Qdrant 1.19.0 development binary

Python packages are always installed inside `.venv`, never into system Python.

## One-time setup

```powershell
cd D:\code\leetcode\nexus-brain

# Python/Node dependencies (existing S0 step)
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements\dev.txt
corepack pnpm install

# S1: fetch the pinned Windows Qdrant binary used by the desktop supervisor
.\scripts\bootstrap-runtime.ps1
```

## Main launch command

This is the normal S1 development entry point. **Do not manually start API/Qdrant/Worker first.**

```powershell
corepack pnpm --dir apps/desktop run dev
```

Expected desktop state:

```text
api       ready
qdrant    ready
worker    ready
Desktop runtime ready
```

A second Nexus-Brain launch focuses the existing window instead of spawning another runtime set.
Closing the application waits for API/Worker graceful shutdown and terminates remaining children.

## Optional component-only debugging

These commands exist only for troubleshooting individual services:

```powershell
.\scripts\dev-api.ps1 -Port 8000
.\scripts\dev-worker.ps1 -Port 8001
```

Health contracts:

```text
GET /health/live
GET /health/ready
GET /version
```

Qdrant uses its native `/readyz` endpoint.

## Automated S1 checks

```powershell
.\scripts\check.ps1
```

The final G1 manual gate additionally verifies:

1. Launch only `corepack pnpm --dir apps/desktop run dev`.
2. API, Qdrant and Worker all become `ready` in the desktop UI.
3. Record their PIDs from the UI.
4. Launch Nexus-Brain again: the existing window is focused; no second service set appears.
5. Close Nexus-Brain.
6. Confirm the three recorded PIDs no longer exist.
7. Relaunch and confirm Qdrant uses the same application data directory.

## Phase boundaries

- S1: desktop process lifecycle only.
- S2: SQLite/Alembic/core schema/Workspace isolation.
- S3: Model Provider settings and chat streaming.
- S4: durable ingestion/job queue + Qdrant indexing.

This boundary is deliberate: S1 must not hide unfinished storage/model functionality behind mock data.

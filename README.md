# Nexus-Brain 2.0

Local-first AI Knowledge & Action Agent Workspace.

S0 established the engineering baseline, S1 established the Tauri-managed desktop runtime, and S2
adds the first persistent business boundary: **Workspace + SQLite storage**.

## Current phase: S2 Storage / Workspace

The desktop runtime remains the only normal entry point:

```text
Nexus Brain (Tauri)
├─ FastAPI API
│  └─ SQLite / Alembic
│     ├─ workspaces
│     └─ app_state
├─ Local Worker
└─ Qdrant
```

Durable business data is stored under the application data directory. The S2 SQLite database is:

```text
<app-data>/database/nexus-brain.db
```

The database enables WAL mode, foreign keys and a bounded busy timeout. API readiness now includes a
real SQLite query after migrations have completed.

## S2 boundary

S2 implements:

- SQLite storage runtime and idempotent Alembic migrations;
- Workspace create/list/read/update/archive;
- persistent active Workspace Context;
- Tauri-to-local-API bridge for the webview;
- desktop Workspace shell;
- restart persistence tests.

S2 intentionally does **not** implement document ingestion, embeddings, chat, model providers,
Agent execution or durable jobs. Those remain owned by later phases.

## Development prerequisites

- Python 3.12 project virtual environment: `.venv`
- Node.js + Corepack; project-pinned pnpm
- Rust stable MSVC + Visual Studio C++ Build Tools
- Qdrant 1.19.0 development runtime from S1

Python packages are always installed into the project `.venv`, never system Python.

## Apply S2 dependencies

After extracting the S2 incremental patch over the G1 checkpoint:

```powershell
cd D:\code\leetcode\nexus-brain
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements\dev.txt
corepack pnpm install
```

No new standalone runtime must be started for S2.

## Main launch command

```powershell
corepack pnpm --dir apps/desktop run dev
```

The expected S2 user flow is:

```text
launch desktop
  → API migrates/opens SQLite
  → runtime becomes ready
  → create Workspace
  → Workspace becomes active
  → close app
  → relaunch
  → Workspace + active selection are restored
```

## Optional API-only debugging

Use component-only commands only when debugging the API. The normal product entry remains Tauri.

```powershell
.\scripts\dev-api.ps1 -Port 8000
```

Useful S2 endpoints:

```text
GET    /health/ready
GET    /api/v1/storage/status
GET    /api/v1/workspaces
POST   /api/v1/workspaces
GET    /api/v1/workspaces/{workspace_id}
PATCH  /api/v1/workspaces/{workspace_id}
POST   /api/v1/workspaces/{workspace_id}/archive
GET    /api/v1/workspace-context
PUT    /api/v1/workspace-context
```

Hard delete is intentionally not exposed in S2.

## Automated G2 checks

```powershell
.\scripts\check.ps1
```

The test suite covers database bootstrap, WAL/foreign-key pragmas, migration idempotency, Workspace
CRUD, soft archive, duplicate active-name protection, active context and API-restart persistence.

## Manual G2 gate

1. Run `corepack pnpm --dir apps/desktop run dev`.
2. Confirm API/Qdrant/Worker are ready.
3. Create at least two workspaces.
4. Select the second workspace and rename it.
5. Close Nexus-Brain normally.
6. Confirm the S1 child-process shutdown check still passes.
7. Relaunch with the same command.
8. Confirm both workspaces still exist and the second workspace is still active.
9. Confirm Storage shows `WAL`, `Foreign keys ON`, and migration `20260815_0001`.
10. Archive the active workspace and confirm another active workspace is selected automatically.

G2 passes only after automated checks and this persistence/restart flow both pass.

## Phase boundaries

- S2: persistent SQLite + Workspace isolation.
- S3: Model Provider abstraction, encrypted/appropriate secret handling and chat transport.
- S4: ingestion + durable jobs + Qdrant indexing.
- S5: QueryGraph / Hybrid RAG.

# Nexus-Brain 2.0

Local-first AI Knowledge & Action Agent Workspace.

S0 established the engineering baseline, S1 established the Tauri-managed desktop runtime, S2
added persistent Workspace/SQLite state, and S3 adds the shared **Model Gateway** used by later
Chat, Research, Agent, ingestion and evaluation features.

## Current phase: S3 Model Gateway

The normal entry point remains the desktop app:

```text
Nexus Brain (Tauri)
├─ FastAPI API
│  ├─ SQLite / Alembic
│  │  ├─ workspaces / app_state
│  │  └─ model_providers / model_profiles / model_settings
│  └─ Model Gateway
│     ├─ OpenAI Responses adapter
│     ├─ OpenAI-compatible Chat Completions adapter
│     ├─ Embeddings adapter
│     └─ timeout / retry / normalized errors
├─ Local Worker
└─ Qdrant
```

Provider configuration is ordinary business state and is stored in SQLite. Provider API keys are
**not** SQLite fields: the production backend stores them through the operating-system credential
store. Vue receives only `has_credential`, never the secret value.

## S3 boundary

S3 implements:

- provider configuration and enable/disable state;
- OS-backed credential storage abstraction;
- model registry with capability metadata;
- default generation / embedding model bindings;
- OpenAI Responses generation;
- generic OpenAI-compatible Chat Completions generation;
- embeddings;
- normalized streaming from provider SSE → FastAPI NDJSON → Rust Tauri Channel → Vue;
- timeout/retry policy and stable model error codes;
- provider connectivity test;
- desktop Model Settings / gateway smoke-test UI;
- runtime-token protection for `/api/v1/*` when Tauri manages the API.

S3 intentionally does **not** implement conversations, RAG, document ingestion, tool execution,
memory or durable jobs. Those remain owned by later phases.

## Development prerequisites

- Python 3.12 project virtual environment: `.venv`
- Node.js + Corepack; project-pinned pnpm
- Rust stable MSVC + Visual Studio C++ Build Tools
- Qdrant 1.19.0 development runtime from S1

Python packages are always installed into the project `.venv`, never system Python.

## Apply S3 dependencies

After extracting the S3 incremental patch over the clean G2 checkpoint:

```powershell
cd nexus-brain
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements\dev.txt
python -m pip check
corepack pnpm install
```

`keyring` is now a runtime dependency because model credentials are stored through the host OS
credential backend. Do not add model API keys to `.env`.

## Automated G3 checks

```powershell
.\scripts\check.ps1
```

The Python test suite now covers provider/model persistence, credential isolation, URL validation,
capability routing, OpenAI and OpenAI-compatible response normalization, embeddings, retries,
authentication failures, normalized streaming, provider-disable behavior and desktop runtime-token
protection.

## Main launch command

```powershell
corepack pnpm --dir apps/desktop run dev
```

Do not normally start API, Worker and Qdrant in separate terminals; S1 made Tauri the runtime owner.

## S3 manual gateway flow

1. Launch the desktop with the main command above.
2. Confirm API / Worker / Qdrant are READY and the S2 Workspace state is still present.
3. Open **Models** and add an OpenAI or OpenAI-compatible provider.
4. For a remote provider, use HTTPS. Plain HTTP is accepted only for loopback local servers.
5. If the provider needs a key, enter it and save it. The UI must show only stored/not-stored state.
6. Run **Test connection**.
7. Register a model and declare only capabilities it actually supports.
8. Bind a default generation model (and embedding model when available).
9. Run both **Generate** and **Stream** smoke tests.
10. Close the app, confirm child PIDs exit, relaunch, and confirm provider/model/default settings persist.
11. Confirm the API key is not present in SQLite, logs, `runtime.json`, `.env`, API responses or Git.

A live provider smoke test requires credentials supplied by the developer/user; no provider secret is
bundled in the repository or test fixtures.

## Useful S3 API endpoints

```text
GET    /api/v1/model-providers
POST   /api/v1/model-providers
GET    /api/v1/model-providers/{provider_id}
PATCH  /api/v1/model-providers/{provider_id}
PUT    /api/v1/model-providers/{provider_id}/credential
DELETE /api/v1/model-providers/{provider_id}/credential
POST   /api/v1/model-providers/{provider_id}/test

GET    /api/v1/models
POST   /api/v1/models
PATCH  /api/v1/models/{model_id}
GET    /api/v1/model-settings
PUT    /api/v1/model-settings

POST   /api/v1/model-gateway/generate
POST   /api/v1/model-gateway/embeddings
POST   /api/v1/model-gateway/stream
```

When the API is Tauri-managed, `/api/v1/*` requires the ephemeral desktop runtime token. The Rust
bridge injects it; Vue never receives it. API-only developer mode can run without this token.

## Optional API-only debugging

```powershell
.\scripts\dev-api.ps1 -Port 8000
```

## Phase boundaries

- S2: persistent SQLite + Workspace isolation — PASS.
- S3: secure provider/model gateway + streaming — current phase.
- S4: ingestion + durable jobs + Qdrant indexing.
- S5: QueryGraph / Hybrid RAG.

## GitHub 托管与部署

请见 [GitHub 托管与部署说明](docs/GITHUB_DEPLOYMENT.md)。

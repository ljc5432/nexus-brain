# Local concurrency and overload contract

Nexus-Brain runs one API and one Worker per local data directory. This work targets
simultaneous conversations, document ingestion and background model calls on that
desktop. It does not turn SQLite or the desktop supervisor into a multi-user cloud
service. Research and Action retain one consumer each; tool approval and external
side-effect semantics are unchanged.

## Resource budgets

| Resource | Default | Enforcement |
| --- | ---: | --- |
| API product requests in flight | 64 | Reject before body parsing with `429 API_BUSY` |
| Multipart uploads in flight | 2 | Reject before body parsing with `429 UPLOAD_BUSY` |
| Upload payload | 20 MiB | Known Content-Length required; request envelope allows 64 KiB overhead; file validated separately |
| Assistant streams | 8 | `429 ASSISTANT_BUSY` before streaming response headers |
| Streams in the same conversation | 1 | `409 CONVERSATION_BUSY`; rename/archive also blocked during a stream |
| Active provider calls, API + Worker combined | 4 | Shared OS file locks; includes embeddings, generation, discovery, structured output and streams |
| Waiting provider calls per process | 16 | Bounded memory queue, `MODEL_BUSY` on excess |
| Model queue deadline | 2 s | `MODEL_BUSY`; no upstream request sent for a rejected call |
| Ingestion consumers | 2 | Overlap model/index I/O; parser preparation serialized in a joined background thread |
| Pending + running ingestion jobs, all workspaces | 64 | Upload/delete/retry producers share one admission critical section |
| SQLite connections per process | 8 | No overflow; pool wait at most 1 s; SQLite busy timeout remains 5 s |

Relevant environment settings are `NEXUS_MODEL_MAX_CONCURRENCY`,
`NEXUS_MODEL_MAX_WAITERS`, `NEXUS_MODEL_QUEUE_TIMEOUT_SECONDS`,
`NEXUS_INGESTION_CONCURRENCY`, `NEXUS_INGESTION_MAX_BACKLOG`,
`NEXUS_UPLOAD_CONCURRENCY` and `NEXUS_ASSISTANT_CONCURRENCY`.
Both sidecars must use the same data directory and model concurrency setting.
Health probes bypass product request admission.

## Ownership, cancellation and retries

OS locks are nonblocking and work across processes on a local filesystem. Closing a
handle or terminating its process releases ownership; no clock-based lease expires
while its owner still runs. The API and Worker each hold a separate role lock for
their entire lifespan. A second instance cannot run migrations/recovery against an
active owner. Do not remove lock files or move the runtime directory while running.
Network filesystems and multiple hosts are outside this contract.

An ingestion claim still uses the existing SQLite compare-and-set update. More
consumer slots do not replace durable ownership. Shutdown joins an in-progress
parser thread before releasing the role lock, because Python cannot kill a thread
safely. If an OS process is forcibly killed, its thread terminates with it and the
next exclusive Worker recovers durable running jobs through the existing retry
policy. Readiness now fails if a configured consumer task has stopped.

A model call owns one shared slot through retries, backoff and the full lifetime
of its response stream. Closing or cancelling an async generator releases the
provider connection and slot. Resolving an immutable provider target ends a clean
read transaction before waiting for model capacity/network I/O. Caller-owned
pending writes are never implicitly committed by this optimization.

A disconnected assistant stream keeps its partial text and records
`failed / ASSISTANT_CANCELLED`. API startup converts pending messages left by an
abrupt exit to `failed / ASSISTANT_INTERRUPTED` under exclusive API ownership.
The Rust bridge preserves HTTP status, error code/message and Retry-After for
pre-stream rejection. Errors after streaming headers remain explicit NDJSON error
events. Vue guards send before creating the first conversation and limits upload
IPC allocation to one at a time; stale knowledge refreshes cannot replace a newly
selected workspace's state.

`429` / database `503` include `Retry-After: 1`. There is no transparent retry of
assistant messages or uploads. A simultaneous same-conversation conflict creates
no new turn. Sequential replay after a successful request is still a new turn:
durable client-request idempotency is not provided. After ambiguous connection
failure, inspect the persisted conversation/job before intentionally resending.

## Reproducible measurement

```powershell
.venv\Scripts\python.exe scripts/benchmark_concurrency.py --output build/concurrency/run.json --assert-targets
.venv\Scripts\python.exe -m pytest tests/reliability/test_concurrency.py
```

The benchmark creates and removes its own temporary data directory, injects an
in-memory credential store, and never accesses a real provider or keyring. Its API
uses real loopback TCP HTTP. The mock provider has capacity 4 and a fixed 200 ms
service time. A 50 ms parser delay is explicitly injected in addition to actual
Markdown/text parsing, SQLite writes and chunk construction. The vector index is
in memory. API and ingestion use distinct model runtimes sharing the same budget;
separate subprocess tests verify cross-process locks and forced-exit release.

The benchmark exercises:

1. A 32-request model burst, counting actual completed responses separately from
   local rejection and upstream rate limiting.
2. Eight simultaneous sends to one conversation, checking completed answers and
   persisted message count, rather than treating every HTTP 200 stream as success.
3. Twenty uploads with no consumer and a test backlog of 16, followed by draining
   all admitted jobs. Record final job state, attempt counts, chunks and completions/s.
4. Eight independent conversations plus twelve ingestion jobs running together.
   The API has no Qdrant configured; these questions use model-only fallback.
5. Health response latency and event loop scheduling lag throughout each phase.

Acceptance declared before repeated comparison: upstream peak <= 4 and no upstream
429; >= 20 completed model calls in the 32-call burst, with only HTTP 200/local 429;
one completed same-conversation answer plus seven HTTP 409 and exactly two persisted
messages; 16 admitted ingestion jobs all succeed with one attempt each, four excess
uploads receive 429; all 8 independent mixed questions and 12 mixed jobs complete;
ingestion-phase health p95 < 100 ms. Performance comparisons use three sequential
runs per revision on the same machine; completion rate is normalized by jobs actually
completed, since the baseline does not enforce the new backlog bound.

The JSON files and [comparison report](benchmarks/concurrency-results.md) disclose
the fixture and results. These numbers measure local application scheduling and
backpressure with controlled dependencies. They do not measure real LLM tokens/s,
external provider quotas, real Qdrant search throughput, CPU-heavy OCR performance,
native WebView frame rate, or simultaneous users across machines.

<script setup lang="ts">
import { computed, onMounted } from "vue";

import { useDiagnosticsStore } from "../stores/diagnostics";
import { useRuntimeStore } from "../stores/runtime";
import type { DiagnosticEvent } from "../types/diagnostics";

const diagnostics = useDiagnosticsStore();
const runtime = useRuntimeStore();

const visibleTraces = computed(() => {
  const traces = diagnostics.snapshot?.recent_traces ?? [];
  const runId = diagnostics.focusRunId;
  if (!runId) return traces.slice(0, 12);
  return traces.filter(
    (trace) =>
      trace.trace_id === runId ||
      trace.events.some((event) => event.run_id === runId || event.operation_id === runId),
  );
});

const visibleOperations = computed(() => {
  const events = diagnostics.snapshot?.recent_operations ?? [];
  const runId = diagnostics.focusRunId;
  if (!runId) return events;
  return events.filter((event) => event.run_id === runId || event.operation_id === runId);
});

const visibleErrors = computed(() => {
  const events = diagnostics.snapshot?.recent_errors ?? [];
  const runId = diagnostics.focusRunId;
  if (!runId) return events;
  return events.filter((event) => event.run_id === runId || event.operation_id === runId);
});

const services = computed(() => {
  if (!runtime.snapshot) return [];
  return [runtime.snapshot.api, runtime.snapshot.qdrant, runtime.snapshot.worker];
});

function formatDuration(value: number | null): string {
  if (value === null) return "—";
  if (value < 1000) return `${value} ms`;
  return `${(value / 1000).toFixed(2)} s`;
}

function formatTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleTimeString();
}

function eventIdentity(event: DiagnosticEvent): string {
  return event.trace_id ?? event.run_id ?? event.operation_id ?? "—";
}

function formatAttributes(attributes: Record<string, unknown>): string {
  return JSON.stringify(attributes, null, 2);
}

async function exportDiagnostics(): Promise<void> {
  await runtime.refreshLogs();
  await diagnostics.exportBundle(runtime.snapshot, runtime.logs);
}

onMounted(() => {
  void Promise.all([diagnostics.refresh(), runtime.refreshLogs()]);
});
</script>

<template>
  <section class="diagnostics-shell">
    <header class="diagnostics-header">
      <div>
        <p class="eyebrow">S6 · OBSERVABILITY</p>
        <h2>Diagnostics</h2>
        <p>Local traces, timings and failures without prompts, responses, document bodies or secrets.</p>
      </div>
      <div class="actions diagnostics-actions">
        <button type="button" :disabled="diagnostics.loading" @click="diagnostics.refresh">
          {{ diagnostics.loading ? "Refreshing..." : "Refresh" }}
        </button>
        <button
          type="button"
          class="secondary"
          :disabled="diagnostics.exporting"
          @click="exportDiagnostics"
        >
          {{ diagnostics.exporting ? "Exporting..." : "Export diagnostics" }}
        </button>
      </div>
    </header>

    <p v-if="diagnostics.error" class="error">{{ diagnostics.error }}</p>
    <div v-if="diagnostics.focusRunId" class="diagnostics-focus-banner">
      <span>Focused Research run <code>{{ diagnostics.focusRunId }}</code></span>
      <button type="button" class="secondary small" @click="diagnostics.clearFocusRun">Show all traces</button>
    </div>
    <p v-if="diagnostics.lastExport" class="diagnostics-export-result">
      Exported {{ diagnostics.lastExport.event_count }} events to
      <code>{{ diagnostics.lastExport.path }}</code>
    </p>

    <div class="diagnostics-grid runtime-health-grid">
      <article v-for="service in services" :key="service.name" class="diagnostics-card">
        <div class="diagnostics-card-head">
          <strong>{{ service.name }}</strong>
          <span class="diagnostics-status" :class="service.status">{{ service.status }}</span>
        </div>
        <dl class="diagnostics-kv">
          <div><dt>PID</dt><dd>{{ service.pid ?? "—" }}</dd></div>
          <div><dt>Endpoint</dt><dd>{{ service.base_url ?? "—" }}</dd></div>
        </dl>
      </article>
    </div>

    <section class="diagnostics-section">
      <div class="diagnostics-section-head">
        <div>
          <p class="eyebrow">PERFORMANCE</p>
          <h3>P50 / P95 latency</h3>
        </div>
        <small v-if="diagnostics.snapshot">
          {{ diagnostics.snapshot.retention.backup_count }} rotated files ·
          {{ Math.round(diagnostics.snapshot.retention.max_file_bytes / 1024 / 1024) }} MB each ·
          {{ diagnostics.snapshot.retention.log_retention_days }}d stale logs ·
          cleanup every {{ Math.round(diagnostics.snapshot.retention.cleanup_interval_seconds / 3600) }}h ·
          {{ diagnostics.snapshot.retention.diagnostics_max_exports }} exports max
        </small>
      </div>
      <div v-if="diagnostics.snapshot?.metrics.length" class="diagnostics-metrics">
        <article v-for="metric in diagnostics.snapshot.metrics" :key="metric.name" class="metric-card">
          <strong>{{ metric.name }}</strong>
          <span>{{ metric.count }} runs</span>
          <dl>
            <div><dt>P50</dt><dd>{{ formatDuration(metric.p50_ms) }}</dd></div>
            <div><dt>P95</dt><dd>{{ formatDuration(metric.p95_ms) }}</dd></div>
            <div><dt>Avg</dt><dd>{{ formatDuration(metric.average_ms) }}</dd></div>
            <div><dt>Fail</dt><dd>{{ metric.failure }}</dd></div>
          </dl>
        </article>
      </div>
      <p v-else class="diagnostics-empty">Run an ingestion, retrieval or Assistant request to collect metrics.</p>
    </section>

    <section class="diagnostics-section">
      <div class="diagnostics-section-head">
        <div>
          <p class="eyebrow">CORRELATED TRACES</p>
          <h3>Trace detail</h3>
        </div>
        <small>HTTP requests use trace IDs; durable ingestion uses job/run IDs.</small>
      </div>
      <div v-if="visibleTraces.length" class="diagnostics-traces">
        <details
          v-for="trace in visibleTraces"
          :key="trace.trace_id"
          class="diagnostics-trace-card"
        >
          <summary>
            <span>
              <strong>{{ trace.kind }}</strong>
              <code>{{ trace.trace_id.slice(0, 18) }}</code>
            </span>
            <span>
              {{ trace.event_count }} events · {{ formatDuration(trace.duration_ms) }}
              <b class="diagnostics-status" :class="trace.status">{{ trace.status }}</b>
            </span>
          </summary>
          <ol class="diagnostics-trace-events">
            <li v-for="event in trace.events" :key="`${event.timestamp}-${event.event}`">
              <div>
                <time>{{ formatTime(event.timestamp) }}</time>
                <strong>{{ event.event }}</strong>
                <span>{{ formatDuration(event.duration_ms) }}</span>
              </div>
              <pre v-if="Object.keys(event.attributes).length"><code>{{ formatAttributes(event.attributes) }}</code></pre>
            </li>
          </ol>
        </details>
      </div>
      <p v-else class="diagnostics-empty">No correlated trace is available yet.</p>
    </section>

    <section class="diagnostics-section">
      <div class="diagnostics-section-head">
        <div>
          <p class="eyebrow">TRACE TIMELINE</p>
          <h3>Recent operations</h3>
        </div>
      </div>
      <div class="diagnostics-table-wrap">
        <table class="diagnostics-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Operation</th>
              <th>Service</th>
              <th>Status</th>
              <th>Duration</th>
              <th>Trace / Run</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="event in visibleOperations" :key="`${event.timestamp}-${event.event}-${eventIdentity(event)}`">
              <td>{{ formatTime(event.timestamp) }}</td>
              <td>
                <strong>{{ event.event }}</strong>
                <small v-if="event.error_code">{{ event.error_code }}</small>
              </td>
              <td>{{ event.service ?? event.component ?? "—" }}</td>
              <td><span class="diagnostics-status" :class="event.status ?? ''">{{ event.status ?? "—" }}</span></td>
              <td>{{ formatDuration(event.duration_ms) }}</td>
              <td><code>{{ eventIdentity(event).slice(0, 16) }}</code></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="diagnostics-section">
      <div class="diagnostics-section-head">
        <div>
          <p class="eyebrow">FAILURES</p>
          <h3>Recent errors</h3>
        </div>
      </div>
      <div v-if="visibleErrors.length" class="diagnostics-error-list">
        <article
          v-for="event in visibleErrors"
          :key="`${event.timestamp}-${event.event}-${eventIdentity(event)}`"
          class="diagnostics-error-card"
        >
          <div>
            <strong>{{ event.error_code ?? event.event }}</strong>
            <span>{{ event.component ?? event.service ?? "unknown" }}</span>
          </div>
          <div>
            <span>{{ formatTime(event.timestamp) }}</span>
            <code>{{ eventIdentity(event).slice(0, 16) }}</code>
          </div>
        </article>
      </div>
      <p v-else class="diagnostics-empty">No recent failures were recorded.</p>
    </section>

    <details class="diagnostics-section runtime-log-block">
      <summary>Desktop runtime log bridge</summary>
      <div class="actions">
        <button type="button" class="secondary" @click="runtime.refreshLogs">Refresh runtime logs</button>
      </div>
      <pre v-if="runtime.logs.length"><code>{{ runtime.logs.map((item) => `[${item.service}/${item.stream}] ${item.line}`).join("\n") }}</code></pre>
      <p v-else class="diagnostics-empty">No runtime log lines are currently buffered.</p>
    </details>
  </section>
</template>

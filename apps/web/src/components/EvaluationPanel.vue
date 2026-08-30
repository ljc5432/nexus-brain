<script setup lang="ts">
import { computed, ref, watch } from "vue";

import { useEvaluationStore } from "../stores/evaluation";
import type { EvalCaseBinding, EvalCaseDefinition, FeedbackCandidate } from "../types/evaluation";

const props = defineProps<{
  workspaceName: string | null;
  hasWorkspace: boolean;
}>();

const emit = defineEmits<{
  openDiagnostics: [runId: string];
}>();

const evaluation = useEvaluationStore();
const selectedDatasetKey = ref("");
const label = ref("G10 release candidate");
const codeRevision = ref("unknown");
const strictGate = ref(true);
const baselineRunId = ref("");
const bindingsText = ref("{}");
const compareBaseline = ref("");
const compareCandidate = ref("");
const localError = ref<string | null>(null);

const feedbackSourceType = ref<FeedbackCandidate["source_type"]>("research");
const feedbackSourceRunId = ref("");
const feedbackRating = ref<FeedbackCandidate["rating"]>("down");
const feedbackReason = ref("");
const feedbackCaseText = ref("");

const selectedDataset = computed(() => {
  const [datasetId, version] = selectedDatasetKey.value.split("@", 2);
  return evaluation.datasets.find(
    (item) => item.dataset_id === datasetId && item.version === version,
  ) ?? null;
});

const hardRules = computed(
  () => evaluation.detail?.gate?.rules.filter((item) => item.hard_gate) ?? [],
);
const qualityRules = computed(
  () => evaluation.detail?.gate?.rules.filter((item) => !item.hard_gate) ?? [],
);
const aggregateMetrics = computed(() => evaluation.aggregateMetrics);
const pendingFeedback = computed(() => evaluation.feedback.filter((item) => item.status === "pending"));

watch(
  () => evaluation.datasets,
  (datasets) => {
    if (selectedDatasetKey.value || datasets.length === 0) return;
    const preferred = datasets.find((item) => item.dataset_id === "g10-release-candidate") ?? datasets[0];
    selectedDatasetKey.value = `${preferred.dataset_id}@${preferred.version}`;
  },
  { immediate: true },
);

function formatDate(value: string | null): string {
  if (!value) return "—";
  return new Date(value).toLocaleString();
}

function formatMetric(value: number | null): string {
  if (value === null) return "missing";
  if (Math.abs(value) >= 100) return value.toFixed(0);
  return value.toFixed(4);
}

function parseBindings(): Record<string, EvalCaseBinding> {
  const parsed = JSON.parse(bindingsText.value) as unknown;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Bindings must be a JSON object keyed by case_id.");
  }
  return parsed as Record<string, EvalCaseBinding>;
}

async function runEvaluation(): Promise<void> {
  localError.value = null;
  if (!selectedDataset.value) {
    localError.value = "Select an evaluation dataset.";
    return;
  }
  try {
    await evaluation.runEvaluation({
      dataset_id: selectedDataset.value.dataset_id,
      version: selectedDataset.value.version,
      label: label.value.trim() || null,
      baseline_run_id: baselineRunId.value.trim() || null,
      strict_gate: strictGate.value,
      code_revision: codeRevision.value.trim() || "unknown",
      bindings: parseBindings(),
    });
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}

async function runComparison(): Promise<void> {
  localError.value = null;
  if (!compareBaseline.value || !compareCandidate.value) {
    localError.value = "Choose both baseline and candidate runs.";
    return;
  }
  try {
    await evaluation.compare(compareBaseline.value, compareCandidate.value);
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}

function parseFeedbackCase(): EvalCaseDefinition | null {
  const text = feedbackCaseText.value.trim();
  if (!text) return null;
  const parsed = JSON.parse(text) as unknown;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Proposed EvalCase must be a JSON object.");
  }
  return parsed as EvalCaseDefinition;
}

async function submitFeedback(): Promise<void> {
  localError.value = null;
  if (!props.hasWorkspace) {
    localError.value = "Select a Workspace before recording feedback.";
    return;
  }
  if (!feedbackSourceRunId.value.trim() || !feedbackReason.value.trim()) {
    localError.value = "Feedback requires a source run and reason.";
    return;
  }
  try {
    await evaluation.createFeedback({
      source_type: feedbackSourceType.value,
      source_run_id: feedbackSourceRunId.value.trim(),
      rating: feedbackRating.value,
      reason: feedbackReason.value.trim(),
      proposed_case: parseFeedbackCase(),
    });
    feedbackReason.value = "";
    feedbackCaseText.value = "";
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}

async function reviewFeedback(candidate: FeedbackCandidate, decision: "confirm" | "reject"): Promise<void> {
  localError.value = null;
  if (decision === "confirm" && candidate.proposed_case === null) {
    localError.value = "Add a proposed EvalCase before confirming this feedback candidate.";
    return;
  }
  try {
    await evaluation.reviewFeedback(
      candidate.id,
      decision,
      decision === "confirm" ? candidate.proposed_case : null,
      null,
    );
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}
</script>

<template>
  <section class="evaluation-shell">
    <aside class="evaluation-sidebar">
      <div class="action-sidebar-head">
        <div>
          <p class="eyebrow">S10 · EVALUATION</p>
          <strong>{{ workspaceName ?? "Global quality system" }}</strong>
        </div>
        <button type="button" class="secondary small" :disabled="evaluation.loading" @click="evaluation.refresh">
          Refresh
        </button>
      </div>

      <div class="evaluation-run-list">
        <p v-if="evaluation.loading" class="muted">Loading evaluation runs…</p>
        <p v-else-if="evaluation.runs.length === 0" class="empty-copy">No persisted evaluation run yet.</p>
        <button
          v-for="run in evaluation.runs"
          :key="run.id"
          type="button"
          class="action-run-row"
          :class="{ active: run.id === evaluation.activeRunId }"
          @click="evaluation.selectRun(run.id)"
        >
          <span class="action-run-row-head">
            <b class="evaluation-gate" :class="run.gate_status ?? 'warn'">{{ run.gate_status ?? run.status }}</b>
            <small>{{ formatDate(run.updated_at) }}</small>
          </span>
          <strong>{{ run.label ?? run.dataset_id }}</strong>
          <small>{{ run.dataset_id }} · {{ run.dataset_version }}</small>
        </button>
      </div>
    </aside>

    <div class="evaluation-main">
      <header class="action-main-head">
        <div>
          <p class="eyebrow">RELEASE QUALITY SYSTEM</p>
          <h2>Dataset → metrics → judge → reliability/security → release gate</h2>
          <p class="muted">All displayed values come from persisted evaluation results. Missing metrics remain missing.</p>
        </div>
      </header>

      <section class="evaluation-launch action-section">
        <div class="action-section-head">
          <div>
            <p class="eyebrow">RUN</p>
            <h3>Evaluate a versioned dataset</h3>
          </div>
          <span>{{ evaluation.datasets.length }} datasets</span>
        </div>
        <div class="evaluation-form-grid">
          <label>
            Dataset
            <select v-model="selectedDatasetKey">
              <option v-for="dataset in evaluation.datasets" :key="`${dataset.dataset_id}@${dataset.version}`" :value="`${dataset.dataset_id}@${dataset.version}`">
                {{ dataset.name }} · {{ dataset.version }}
              </option>
            </select>
          </label>
          <label>
            Label
            <input v-model="label" />
          </label>
          <label>
            Code revision
            <input v-model="codeRevision" placeholder="git commit / candidate label" />
          </label>
          <label>
            Baseline run (optional)
            <select v-model="baselineRunId">
              <option value="">None</option>
              <option v-for="run in evaluation.runs" :key="run.id" :value="run.id">{{ run.label ?? run.id }}</option>
            </select>
          </label>
        </div>
        <label class="evaluation-bindings">
          Runtime bindings JSON
          <textarea v-model="bindingsText" rows="8" spellcheck="false" />
        </label>
        <div class="evaluation-run-actions">
          <label class="evaluation-strict"><input v-model="strictGate" type="checkbox" /> Strict G10 gate</label>
          <button type="button" :disabled="evaluation.running || !selectedDataset" @click="runEvaluation">
            {{ evaluation.running ? "Evaluating…" : "Run Evaluation" }}
          </button>
        </div>
        <p v-if="selectedDataset" class="muted">
          {{ selectedDataset.case_count }} cases · {{ selectedDataset.subjects.join(" / ") }} · fingerprint
          <code>{{ selectedDataset.fingerprint.slice(0, 16) }}</code>
        </p>
      </section>

      <p v-if="localError || evaluation.error" class="error action-error">{{ localError || evaluation.error }}</p>

      <template v-if="evaluation.detail">
        <section class="evaluation-overview action-section">
          <div class="evaluation-gate-hero" :class="evaluation.detail.gate?.status ?? 'warn'">
            <div>
              <p class="eyebrow">RELEASE GATE</p>
              <strong>{{ (evaluation.detail.gate?.status ?? "missing").toUpperCase() }}</strong>
            </div>
            <div>
              <h3>{{ evaluation.detail.run.label ?? evaluation.detail.run.dataset_id }}</h3>
              <p class="muted">
                {{ evaluation.detail.run.dataset_id }} · {{ evaluation.detail.run.dataset_version }} ·
                {{ evaluation.detail.gate?.strict ? "strict" : "development" }}
              </p>
            </div>
          </div>

          <div class="evaluation-metric-grid">
            <article v-for="metric in aggregateMetrics" :key="metric.metric_key" class="evaluation-metric-card">
              <small>{{ metric.metric_key }}</small>
              <strong>{{ formatMetric(metric.value) }}</strong>
              <span>{{ metric.sample_count }} sample{{ metric.sample_count === 1 ? "" : "s" }}</span>
            </article>
          </div>
        </section>

        <section class="action-section">
          <div class="action-section-head">
            <div><p class="eyebrow">G10 RULES</p><h3>Quality and hard safety gates</h3></div>
            <span>{{ evaluation.detail.gate?.rules.length ?? 0 }} rules</span>
          </div>
          <div class="evaluation-rule-grid">
            <article v-for="rule in qualityRules" :key="rule.metric_key" class="evaluation-rule-card" :class="rule.passed === true ? 'pass' : rule.passed === false ? 'fail' : 'warn'">
              <span>{{ rule.metric_key }}</span>
              <strong>{{ formatMetric(rule.observed) }}</strong>
              <small>{{ rule.operator }} {{ rule.threshold }}</small>
            </article>
            <article v-for="rule in hardRules" :key="rule.metric_key" class="evaluation-rule-card hard" :class="rule.passed === true ? 'pass' : rule.passed === false ? 'fail' : 'warn'">
              <span>HARD · {{ rule.metric_key }}</span>
              <strong>{{ formatMetric(rule.observed) }}</strong>
              <small>{{ rule.operator }} {{ rule.threshold }}</small>
            </article>
          </div>
          <ul v-if="evaluation.detail.gate?.violations.length" class="evaluation-violations">
            <li v-for="item in evaluation.detail.gate.violations" :key="item">{{ item }}</li>
          </ul>
        </section>

        <section class="action-section">
          <div class="action-section-head">
            <div><p class="eyebrow">CASES</p><h3>Case-level evidence</h3></div>
            <span>{{ evaluation.detail.cases.length }} cases</span>
          </div>
          <div class="evaluation-case-list">
            <article v-for="item in evaluation.detail.cases" :key="item.id" class="evaluation-case-card">
              <div class="action-card-head">
                <div><b class="evaluation-case-status" :class="item.status">{{ item.status }}</b><strong>{{ item.case_id }}</strong></div>
                <small>{{ item.duration_ms }} ms</small>
              </div>
              <p class="muted">{{ item.subject }} · {{ item.adapter }}</p>
              <p v-if="item.error_code" class="action-warning">{{ item.error_code }}</p>
              <ul v-if="item.violations.length" class="evaluation-violations"><li v-for="violation in item.violations" :key="violation">{{ violation }}</li></ul>
              <div class="evaluation-case-actions">
                <button v-if="item.source_run_id" type="button" class="secondary small" @click="emit('openDiagnostics', item.source_run_id)">Open source Diagnostics</button>
                <details><summary>Result payload</summary><pre><code>{{ JSON.stringify(item.output, null, 2) }}</code></pre></details>
              </div>
            </article>
          </div>
        </section>
      </template>

      <section class="action-section">
        <div class="action-section-head"><div><p class="eyebrow">COMPARE</p><h3>Baseline vs candidate</h3></div></div>
        <div class="evaluation-compare-controls">
          <label>
            Baseline
            <select v-model="compareBaseline">
              <option value="">Select baseline run</option>
              <option v-for="run in evaluation.runs" :key="run.id" :value="run.id">{{ run.label ?? run.id }}</option>
            </select>
          </label>
          <label>
            Candidate
            <select v-model="compareCandidate">
              <option value="">Select candidate run</option>
              <option v-for="run in evaluation.runs" :key="run.id" :value="run.id">{{ run.label ?? run.id }}</option>
            </select>
          </label>
          <button type="button" @click="runComparison">Compare</button>
        </div>
        <table v-if="evaluation.comparison" class="evaluation-table">
          <thead><tr><th>Metric</th><th>Baseline</th><th>Candidate</th><th>Δ</th></tr></thead>
          <tbody>
            <tr v-for="item in evaluation.comparison.metrics" :key="item.metric_key">
              <td>{{ item.metric_key }}</td><td>{{ formatMetric(item.baseline) }}</td><td>{{ formatMetric(item.candidate) }}</td><td>{{ formatMetric(item.delta) }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="action-section">
        <div class="action-section-head">
          <div><p class="eyebrow">FEEDBACK → EVAL</p><h3>Human-reviewed case candidates</h3></div>
          <span>{{ pendingFeedback.length }} pending</span>
        </div>
        <div class="evaluation-form-grid">
          <label>Source type<select v-model="feedbackSourceType"><option value="assistant">Assistant</option><option value="research">Research</option><option value="action">Action</option><option value="evaluation">Evaluation</option></select></label>
          <label>Source run<input v-model="feedbackSourceRunId" placeholder="run UUID" /></label>
          <label>Rating<select v-model="feedbackRating"><option value="down">Needs improvement</option><option value="up">Good result</option></select></label>
          <label>Reason<input v-model="feedbackReason" placeholder="Why should this become an eval case?" /></label>
        </div>
        <label class="evaluation-bindings">Proposed EvalCase JSON (optional)<textarea v-model="feedbackCaseText" rows="7" spellcheck="false" /></label>
        <button type="button" :disabled="!hasWorkspace" @click="submitFeedback">Record feedback candidate</button>

        <div class="evaluation-feedback-list">
          <article v-for="candidate in evaluation.feedback" :key="candidate.id" class="evaluation-case-card">
            <div class="action-card-head"><strong>{{ candidate.source_type }} · {{ candidate.rating }}</strong><b>{{ candidate.status }}</b></div>
            <p>{{ candidate.reason }}</p>
            <small>Source · {{ candidate.source_run_id }}</small>
            <div v-if="candidate.status === 'pending'" class="evaluation-case-actions">
              <button type="button" :disabled="candidate.proposed_case === null" @click="reviewFeedback(candidate, 'confirm')">Confirm as EvalCase</button>
              <button type="button" class="danger" @click="reviewFeedback(candidate, 'reject')">Reject</button>
            </div>
          </article>
        </div>
      </section>
    </div>
  </section>
</template>

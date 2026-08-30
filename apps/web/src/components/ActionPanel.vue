<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";

import { useActionStore } from "../stores/action";
import { useModelStore } from "../stores/models";
import type { ActionApproval, ToolCall } from "../types/action";

const props = defineProps<{
  workspaceName: string | null;
  hasWorkspace: boolean;
}>();

const emit = defineEmits<{
  openDiagnostics: [runId: string];
}>();

const action = useActionStore();
const models = useModelStore();
const draft = ref("");
const editDrafts = reactive<Record<string, string>>({});
const localError = ref<string | null>(null);

const defaultActionModel = computed(() => {
  const id = models.settings.default_generation_model_id;
  if (!id) return null;
  return (
    models.generationModels.find(
      (item) => item.id === id && item.capabilities.structured_output,
    ) ?? null
  );
});

const canCreate = computed(
  () =>
    props.hasWorkspace &&
    Boolean(defaultActionModel.value) &&
    draft.value.trim().length >= 3 &&
    !action.creating,
);

const callById = computed(() => {
  const map = new Map<string, ToolCall>();
  for (const call of action.detail?.tool_calls ?? []) map.set(call.id, call);
  return map;
});

watch(
  () => action.detail?.approvals,
  (approvals) => {
    for (const approval of approvals ?? []) {
      if (!(approval.id in editDrafts)) {
        editDrafts[approval.id] = JSON.stringify(approval.requested_arguments, null, 2);
      }
    }
  },
  { immediate: true },
);

function formatDate(value: string | null): string {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

function formatJson(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function callFor(approval: ActionApproval): ToolCall | null {
  return callById.value.get(approval.tool_call_id) ?? null;
}

async function createRun(): Promise<void> {
  if (!defaultActionModel.value) return;
  localError.value = null;
  try {
    await action.create(draft.value, defaultActionModel.value.id);
    draft.value = "";
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}

async function cancelRun(): Promise<void> {
  localError.value = null;
  try {
    await action.cancel();
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}

async function resolve(approval: ActionApproval, decision: "approve" | "reject"): Promise<void> {
  localError.value = null;
  try {
    await action.resolveApproval(approval.id, decision);
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}

async function resolveEdit(approval: ActionApproval): Promise<void> {
  localError.value = null;
  try {
    const parsed: unknown = JSON.parse(editDrafts[approval.id] ?? "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("Edited arguments must be one JSON object.");
    }
    await action.resolveApproval(
      approval.id,
      "edit",
      parsed as Record<string, unknown>,
    );
  } catch (reason) {
    localError.value = reason instanceof Error ? reason.message : String(reason);
  }
}
</script>

<template>
  <section class="action-shell">
    <aside class="action-sidebar">
      <div class="action-sidebar-head">
        <div>
          <p class="eyebrow">S9 · ACTIONGRAPH</p>
          <strong>{{ workspaceName ?? "No Workspace" }}</strong>
        </div>
        <button type="button" class="secondary small" :disabled="action.loading" @click="action.refresh">
          Refresh
        </button>
      </div>

      <div class="action-run-list">
        <p v-if="action.loading" class="muted">Loading Action runs…</p>
        <p v-else-if="action.runs.length === 0" class="empty-copy">
          Start a controlled ActionGraph run.
        </p>
        <button
          v-for="run in action.runs"
          :key="run.id"
          type="button"
          class="action-run-row"
          :class="{ active: run.id === action.activeRunId }"
          @click="action.selectRun(run.id)"
        >
          <span class="action-run-row-head">
            <b class="action-status" :class="run.status">{{ run.status }}</b>
            <small>{{ formatDate(run.updated_at) }}</small>
          </span>
          <strong>{{ run.goal }}</strong>
          <small>{{ run.current_step ?? "queued" }}</small>
        </button>
      </div>
    </aside>

    <div class="action-main">
      <header class="action-main-head">
        <div>
          <p class="eyebrow">CONTROLLED EXECUTION</p>
          <h2>Plan → policy → approval → execute → verify</h2>
          <p class="muted">
            Side effects are blocked until deterministic policy and required human approval pass.
          </p>
        </div>
      </header>

      <form class="action-composer" @submit.prevent="createRun">
        <textarea
          v-model="draft"
          rows="3"
          :disabled="!hasWorkspace || action.creating"
          placeholder="Describe a goal for the agent to execute with registered tools…"
        />
        <div class="action-composer-foot">
          <span v-if="!hasWorkspace" class="muted">Select a Workspace first.</span>
          <span v-else-if="!defaultActionModel" class="action-warning">
            The default generation model must support structured output.
          </span>
          <span v-else class="muted">
            Model · {{ defaultActionModel.display_name ?? defaultActionModel.model_key }}
          </span>
          <button type="submit" :disabled="!canCreate">
            {{ action.creating ? "Starting…" : "Start Action" }}
          </button>
        </div>
      </form>

      <p v-if="localError || action.error" class="error action-error">
        {{ localError || action.error }}
      </p>

      <div v-if="!action.activeRun" class="action-empty">No Action run selected.</div>

      <div v-else class="action-detail">
        <section class="action-status-card" :class="action.activeRun.status">
          <div>
            <div class="action-status-title">
              <span class="action-status" :class="action.activeRun.status">
                {{ action.activeRun.status }}
              </span>
              <strong>{{ action.activeRun.goal }}</strong>
            </div>
            <p>
              Step <code>{{ action.activeRun.current_step ?? "queued" }}</code>
              · updated {{ formatDate(action.activeRun.updated_at) }}
            </p>
            <p v-if="action.activeRun.error_code" class="action-warning">
              {{ action.activeRun.error_code }}
            </p>
            <p v-if="action.activeRun.cancel_requested && action.activeRun.status !== 'cancelled'" class="action-warning">
              Cancel requested. The worker will stop at the next safe boundary.
            </p>
          </div>
          <div class="action-controls">
            <button
              v-if="['pending', 'running', 'waiting_approval'].includes(action.activeRun.status)"
              type="button"
              class="danger"
              :disabled="action.controlling || action.activeRun.cancel_requested"
              @click="cancelRun"
            >
              {{ action.activeRun.cancel_requested ? "Cancel requested" : "Cancel" }}
            </button>
            <button type="button" class="secondary" @click="emit('openDiagnostics', action.activeRun.id)">
              Open Diagnostics
            </button>
          </div>
        </section>

        <section v-if="action.activeRun.plan" class="action-section">
          <div class="action-section-head">
            <div>
              <p class="eyebrow">PLAN</p>
              <h3>Revision {{ action.activeRun.plan.revision }}</h3>
            </div>
            <span v-if="action.activeRun.plan.replan_reason" class="action-warning">
              {{ action.activeRun.plan.replan_reason }}
            </span>
          </div>
          <p>{{ action.activeRun.plan.plan.summary }}</p>
          <div class="action-plan-list">
            <article
              v-for="(step, index) in action.activeRun.plan.plan.steps"
              :key="`${index}-${step.tool_name}`"
              class="action-plan-card"
            >
              <div class="action-card-head">
                <span>#{{ index + 1 }}</span>
                <code>{{ step.tool_name }}</code>
              </div>
              <h4>{{ step.objective }}</h4>
              <p class="muted">{{ step.reason }}</p>
              <details>
                <summary>Arguments</summary>
                <pre><code>{{ formatJson(step.arguments) }}</code></pre>
              </details>
              <small>Verify · {{ step.success_criteria }}</small>
            </article>
          </div>
        </section>

        <section v-if="action.pendingApprovals.length" class="action-section action-approval-section">
          <div class="action-section-head">
            <div>
              <p class="eyebrow">HUMAN APPROVAL</p>
              <h3>Decision required</h3>
            </div>
            <span>{{ action.pendingApprovals.length }} pending</span>
          </div>
          <article v-for="approval in action.pendingApprovals" :key="approval.id" class="action-approval-card">
            <div class="action-card-head">
              <div>
                <span class="action-risk" :class="approval.risk">{{ approval.risk }}</span>
                <strong>{{ callFor(approval)?.tool_name ?? "tool" }}</strong>
              </div>
              <code>{{ approval.tool_call_id.slice(0, 12) }}</code>
            </div>
            <p>{{ approval.reason }}</p>
            <p v-if="approval.affected_resource" class="muted">
              Affected · {{ approval.affected_resource }}
            </p>
            <label class="action-edit-label">
              Arguments
              <textarea v-model="editDrafts[approval.id]" rows="8" spellcheck="false" />
            </label>
            <div class="action-approval-actions">
              <button type="button" :disabled="action.controlling" @click="resolve(approval, 'approve')">
                Approve
              </button>
              <button type="button" class="secondary" :disabled="action.controlling" @click="resolveEdit(approval)">
                Edit & approve
              </button>
              <button type="button" class="danger" :disabled="action.controlling" @click="resolve(approval, 'reject')">
                Reject
              </button>
            </div>
          </article>
        </section>

        <section class="action-section">
          <div class="action-section-head">
            <div>
              <p class="eyebrow">TOOL LEDGER</p>
              <h3>Calls, policy and results</h3>
            </div>
            <span>{{ action.detail?.tool_calls.length ?? 0 }} calls</span>
          </div>
          <div v-if="action.detail?.tool_calls.length" class="action-tool-list">
            <article v-for="call in action.detail.tool_calls" :key="call.id" class="action-tool-card">
              <div class="action-card-head">
                <div>
                  <span class="action-risk" :class="call.risk">{{ call.risk }}</span>
                  <strong>{{ call.tool_name }}</strong>
                </div>
                <b class="action-status" :class="call.status">{{ call.status }}</b>
              </div>
              <dl class="action-kv">
                <div><dt>Policy</dt><dd>{{ call.policy_decision ?? "pending" }}</dd></div>
                <div><dt>Attempt</dt><dd>{{ call.attempt_no }}</dd></div>
                <div><dt>Result</dt><dd>{{ call.result_ref ?? "—" }}</dd></div>
                <div><dt>Args hash</dt><dd><code>{{ call.args_hash.slice(0, 16) }}</code></dd></div>
              </dl>
              <p v-if="call.policy_reason" class="muted">{{ call.policy_reason }}</p>
              <p v-if="call.error_code" class="action-warning">{{ call.error_code }}</p>
              <details>
                <summary>Arguments / result</summary>
                <pre><code>{{ formatJson({ arguments: call.arguments, result: call.result }) }}</code></pre>
              </details>
            </article>
          </div>
          <p v-else class="muted">No ToolCall has been persisted yet.</p>
        </section>

        <section class="action-section">
          <div class="action-section-head">
            <div>
              <p class="eyebrow">REGISTERED TOOLS</p>
              <h3>Execution allow-list</h3>
            </div>
            <span>{{ action.tools.length }} tools</span>
          </div>
          <div class="action-tool-directory">
            <article v-for="tool in action.tools" :key="tool.name">
              <div class="action-card-head">
                <strong>{{ tool.name }}</strong>
                <span class="action-risk" :class="tool.risk">{{ tool.risk }}</span>
              </div>
              <p>{{ tool.description }}</p>
              <small>
                {{ tool.source.toUpperCase() }}<template v-if="tool.provider"> · {{ tool.provider }}</template>
                · {{ tool.idempotency }} · {{ tool.timeout_seconds }}s
              </small>
            </article>
          </div>
        </section>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import ActionPanel from "./components/ActionPanel.vue";
import DiagnosticsPanel from "./components/DiagnosticsPanel.vue";
import EvaluationPanel from "./components/EvaluationPanel.vue";
import ResearchPanel from "./components/ResearchPanel.vue";
import KnowledgePanel from "./components/KnowledgePanel.vue";
import MemoryPanel from "./components/MemoryPanel.vue";
import WorkspaceAssistant from "./components/WorkspaceAssistant.vue";
import ModelSettingsPanel from "./components/ModelSettingsPanel.vue";
import ServiceCard from "./components/ServiceCard.vue";
import WorkspacePanel from "./components/WorkspacePanel.vue";
import WorkspaceSidebar from "./components/WorkspaceSidebar.vue";
import { useActionStore } from "./stores/action";
import { useAssistantStore } from "./stores/assistant";
import { useDiagnosticsStore } from "./stores/diagnostics";
import { useEvaluationStore } from "./stores/evaluation";
import { useKnowledgeStore } from "./stores/knowledge";
import { useMemoryStore } from "./stores/memory";
import { useModelStore } from "./stores/models";
import { useResearchStore } from "./stores/research";
import { useRuntimeStore } from "./stores/runtime";
import { useWorkspaceStore } from "./stores/workspaces";

const runtime = useRuntimeStore();
const workspaces = useWorkspaceStore();
const models = useModelStore();
const knowledge = useKnowledgeStore();
const memory = useMemoryStore();
const action = useActionStore();
const assistant = useAssistantStore();
const diagnostics = useDiagnosticsStore();
const evaluation = useEvaluationStore();
const research = useResearchStore();
const activeView = ref<
  | "workspace"
  | "knowledge"
  | "assistant"
  | "research"
  | "action"
  | "memory"
  | "models"
  | "evaluation"
  | "diagnostics"
>("workspace");

const services = computed(() => {
  if (!runtime.snapshot) return [];
  return [runtime.snapshot.api, runtime.snapshot.qdrant, runtime.snapshot.worker];
});

async function initializeProductState(): Promise<void> {
  await Promise.all([workspaces.initialize(), models.initialize()]);
  await Promise.all([
    knowledge.initialize(workspaces.context.workspace_id),
    assistant.initialize(workspaces.context.workspace_id),
    research.initialize(workspaces.context.workspace_id),
    action.initialize(workspaces.context.workspace_id),
    memory.initialize(workspaces.context.workspace_id),
    evaluation.initialize(workspaces.context.workspace_id),
  ]);
}

watch(
  () => runtime.ready,
  (ready) => {
    if (ready) void initializeProductState();
  },
);

watch(
  () => workspaces.context.workspace_id,
  (workspaceId, previous) => {
    if (runtime.ready && workspaceId !== previous) {
      void Promise.all([
        knowledge.initialize(workspaceId),
        assistant.initialize(workspaceId),
        research.initialize(workspaceId),
        action.initialize(workspaceId),
        memory.initialize(workspaceId),
        evaluation.initialize(workspaceId),
      ]);
    }
  },
);

watch(
  () => activeView.value,
  (view) => {
    if (runtime.ready && view === "memory") void memory.initialize(workspaces.context.workspace_id);
  },
);

onMounted(() => {
  runtime.startPolling();
  if (runtime.ready) void initializeProductState();
});

onBeforeUnmount(() => {
  runtime.stopPolling();
  knowledge.stopPolling();
  research.stopPolling();
  action.stopPolling();
});

function openRunDiagnostics(runId: string): void {
  diagnostics.focusRun(runId);
  activeView.value = "diagnostics";
}

async function createWorkspace(name: string, description: string | null): Promise<void> {
  try {
    await workspaces.create(name, description);
  } catch {
    // The store keeps the user-facing error. Event handlers intentionally avoid duplicate alerts.
  }
}

async function renameWorkspace(workspaceId: string, name: string): Promise<void> {
  try {
    await workspaces.rename(workspaceId, name);
  } catch (reason) {
    workspaces.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function archiveWorkspace(workspaceId: string): Promise<void> {
  try {
    await workspaces.archive(workspaceId);
  } catch (reason) {
    workspaces.error = reason instanceof Error ? reason.message : String(reason);
  }
}
</script>

<template>
  <main class="app-shell">
    <header class="topbar">
      <div class="brand-block">
        <p class="eyebrow">NEXUS-BRAIN 2.0 · S10</p>
        <strong>Knowledge → Reasoning → Action → Evaluation</strong>
      </div>
      <div class="topbar-actions">
        <nav class="view-tabs" aria-label="Primary views">
          <button type="button" :class="{ active: activeView === 'workspace' }" @click="activeView = 'workspace'">
            Workspace
          </button>
          <button type="button" :class="{ active: activeView === 'knowledge' }" @click="activeView = 'knowledge'">
            Knowledge
          </button>
          <button type="button" :class="{ active: activeView === 'assistant' }" @click="activeView = 'assistant'">
            Assistant
          </button>
          <button type="button" :class="{ active: activeView === 'research' }" @click="activeView = 'research'">
            Research
          </button>
          <button type="button" :class="{ active: activeView === 'action' }" @click="activeView = 'action'">
            Action
          </button>
          <button type="button" :class="{ active: activeView === 'memory' }" @click="activeView = 'memory'">
            Memory
          </button>
          <button type="button" :class="{ active: activeView === 'models' }" @click="activeView = 'models'">
            Models
          </button>
          <button type="button" :class="{ active: activeView === 'evaluation' }" @click="activeView = 'evaluation'">
            Evaluation
          </button>
          <button type="button" :class="{ active: activeView === 'diagnostics' }" @click="activeView = 'diagnostics'">
            Diagnostics
          </button>
        </nav>
        <div class="runtime-pill" :class="{ ready: runtime.ready }">
          <span class="dot" :class="{ ready: runtime.ready }" />
          {{ runtime.ready ? "Runtime ready" : "Runtime starting" }}
        </div>
      </div>
    </header>

    <div v-if="!runtime.insideDesktop" class="browser-notice">
      Browser mode can render the Vue shell, but persistent product APIs are available through the Tauri desktop runtime.
    </div>

    <div v-else-if="activeView === 'workspace'" class="product-layout">
      <WorkspaceSidebar
        :workspaces="workspaces.items"
        :active-id="workspaces.context.workspace_id"
        :disabled="!runtime.ready || workspaces.loading"
        @select="workspaces.select"
        @create="createWorkspace"
      />
      <WorkspacePanel
        :workspace="workspaces.activeWorkspace"
        :storage="workspaces.storage"
        :disabled="!runtime.ready || workspaces.loading"
        @rename="renameWorkspace"
        @archive="archiveWorkspace"
      />
    </div>

    <KnowledgePanel
      v-else-if="runtime.insideDesktop && activeView === 'knowledge'"
      :workspace-name="workspaces.activeWorkspace?.name ?? null"
      :has-workspace="Boolean(workspaces.context.workspace_id)"
      :has-embedding-model="models.embeddingModels.length > 0 && Boolean(models.settings.default_embedding_model_id)"
    />

    <WorkspaceAssistant
      v-else-if="runtime.insideDesktop && activeView === 'assistant'"
      :workspace-name="workspaces.activeWorkspace?.name ?? null"
      :has-workspace="Boolean(workspaces.context.workspace_id)"
      :has-generation-model="models.generationModels.length > 0 && Boolean(models.settings.default_generation_model_id)"
    />

    <ResearchPanel
      v-else-if="runtime.insideDesktop && activeView === 'research'"
      :workspace-name="workspaces.activeWorkspace?.name ?? null"
      :has-workspace="Boolean(workspaces.context.workspace_id)"
      @open-diagnostics="openRunDiagnostics"
    />

    <ActionPanel
      v-else-if="runtime.insideDesktop && activeView === 'action'"
      :workspace-name="workspaces.activeWorkspace?.name ?? null"
      :has-workspace="Boolean(workspaces.context.workspace_id)"
      @open-diagnostics="openRunDiagnostics"
    />

    <MemoryPanel
      v-else-if="runtime.insideDesktop && activeView === 'memory'"
      :workspace-name="workspaces.activeWorkspace?.name ?? null"
      :has-workspace="Boolean(workspaces.context.workspace_id)"
    />

    <ModelSettingsPanel v-else-if="runtime.insideDesktop && activeView === 'models'" />

    <EvaluationPanel
      v-else-if="runtime.insideDesktop && activeView === 'evaluation'"
      :workspace-name="workspaces.activeWorkspace?.name ?? null"
      :has-workspace="Boolean(workspaces.context.workspace_id)"
      @open-diagnostics="openRunDiagnostics"
    />

    <DiagnosticsPanel v-else-if="runtime.insideDesktop && activeView === 'diagnostics'" />

    <p v-if="workspaces.error || models.error || knowledge.error || assistant.error || research.error || action.error || evaluation.error || memory.error" class="error global-error">
      {{ workspaces.error || models.error || knowledge.error || assistant.error || research.error || action.error || evaluation.error || memory.error }}
    </p>
    <p v-if="runtime.error || runtime.snapshot?.last_error" class="error global-error">
      {{ runtime.error || runtime.snapshot?.last_error }}
    </p>

    <details v-if="runtime.insideDesktop && runtime.snapshot" class="runtime-details">
      <summary>Runtime diagnostics</summary>
      <div class="service-grid">
        <ServiceCard v-for="service in services" :key="service.name" :service="service" />
      </div>
      <div class="actions">
        <button type="button" :disabled="runtime.loading" @click="runtime.restart">Restart runtime</button>
        <button type="button" class="secondary" @click="runtime.refreshLogs">Refresh logs</button>
      </div>
      <pre v-if="runtime.logs.length"><code>{{ runtime.logs.map((item) => `[${item.service}/${item.stream}] ${item.line}`).join("\n") }}</code></pre>
    </details>
  </main>
</template>

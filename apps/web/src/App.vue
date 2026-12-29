<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import AppIcon from "./components/AppIcon.vue";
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

type ViewId = typeof activeView.value;
const managingWorkspaces = ref(false);
const navigation: { label: string; items: { id: ViewId; label: string; icon: string }[] }[] = [
  { label: "工作空间", items: [
    { id: "workspace", label: "概览", icon: "grid" },
    { id: "knowledge", label: "知识库", icon: "book" },
    { id: "assistant", label: "智能问答", icon: "chat" },
    { id: "research", label: "深度研究", icon: "research" },
    { id: "action", label: "行动任务", icon: "action" },
    { id: "memory", label: "记忆", icon: "memory" },
  ] },
  { label: "管理", items: [
    { id: "evaluation", label: "评估中心", icon: "chart" },
    { id: "models", label: "模型设置", icon: "model" },
    { id: "diagnostics", label: "运行诊断", icon: "pulse" },
  ] },
];
const workspaceDialog = ref<HTMLElement | null>(null);
let workspaceDialogOpener: HTMLElement | null = null;
watch(managingWorkspaces, async (open) => {
  if (open) {
    workspaceDialogOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    await nextTick();
    workspaceDialog.value?.querySelector<HTMLElement>("button, input, select, [tabindex='0']")?.focus();
  } else {
    workspaceDialogOpener?.focus();
  }
});
function trapWorkspaceFocus(event: KeyboardEvent): void {
  if (event.key !== "Tab") return;
  const controls = Array.from(workspaceDialog.value?.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex='0']") ?? []).filter((element) => element.offsetParent !== null);
  const first = controls[0];
  const last = controls.at(-1);
  if (!first || !last) { event.preventDefault(); return; }
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
}
const activeLabel = computed(() => navigation.flatMap((group) => group.items).find((item) => item.id === activeView.value)?.label ?? "概览");
async function selectWorkspace(event: Event): Promise<void> {
  const id = (event.target as HTMLSelectElement).value;
  if (!id) return;
  try { await workspaces.select(id); } catch (reason) {
    workspaces.error = reason instanceof Error ? reason.message : String(reason);
  }
}

</script>



<template>
  <div class="app-shell">
    <a href="#main-content" class="skip-link">跳转到主要内容</a>
    <aside :inert="managingWorkspaces" class="app-sidebar" aria-label="主导航">
      <button type="button" class="app-brand" @click="activeView = 'workspace'">
        <span class="brand-symbol"><AppIcon name="model" :size="22" /></span>
        <span>Nexus Brain<small>知识与行动工作台</small></span>
      </button>
      <div class="workspace-switcher">
        <span class="nav-caption">当前工作区</span>
        <div class="workspace-select-row">
          <span class="workspace-avatar">{{ workspaces.activeWorkspace?.name.slice(0, 1) || 'N' }}</span>
          <select aria-label="切换工作区" :value="workspaces.context.workspace_id ?? ''" :disabled="!runtime.ready || workspaces.loading" @change="selectWorkspace">
            <option v-if="!workspaces.items.length" value="">创建工作区</option>
            <option v-for="workspace in workspaces.items" :key="workspace.id" :value="workspace.id">{{ workspace.name }}</option>
          </select>
          <button type="button" class="icon-button subtle" aria-label="管理工作区" title="管理工作区" @click="managingWorkspaces = true"><AppIcon name="plus" :size="16" /></button>
        </div>
      </div>
      <nav class="primary-nav" aria-label="工作台页面">
        <template v-for="group in navigation" :key="group.label">
          <p class="nav-caption">{{ group.label }}</p>
          <button v-for="item in group.items" :key="item.id" type="button" :class="['nav-item', { active: activeView === item.id }]" :aria-label="item.label" :title="item.label" :aria-current="activeView === item.id ? 'page' : undefined" @click="activeView = item.id">
            <AppIcon :name="item.icon" /><span>{{ item.label }}</span>
            <span v-if="item.id === 'knowledge' && knowledge.status?.documents_total" class="nav-count">{{ knowledge.status.documents_total }}</span>
          </button>
        </template>
      </nav>
      <div class="sidebar-bottom">
        <AppIcon name="shield" :size="16" />
        <div><strong>属于你的知识空间</strong><small>本地存储 · 模型按配置连接</small></div>
      </div>
    </aside>
    <div :inert="managingWorkspaces" class="app-stage">
      <header class="app-topbar">
        <div class="breadcrumb"><span>{{ workspaces.activeWorkspace?.name || '我的工作台' }}</span><AppIcon name="chevron" :size="13" /><strong>{{ activeLabel }}</strong></div>
        <div class="topbar-right">
          <span class="runtime-pill" :class="{ ready: runtime.ready }"><span class="dot" :class="{ ready: runtime.ready }" />{{ runtime.ready ? '服务已就绪' : '正在启动服务' }}</span>
          <button type="button" class="icon-button subtle" aria-label="打开模型设置" title="模型设置" @click="activeView = 'models'"><AppIcon name="model" /></button>
        </div>
      </header>
      <main id="main-content" class="main-content" :class="{ 'chat-view': activeView === 'assistant' }">
        <div v-if="!runtime.insideDesktop" class="browser-notice">
          <AppIcon name="model" :size="32" /><h1>在桌面端打开你的知识空间</h1>
          <p>文档、会话与任务由本机运行时管理。请启动 Nexus Brain 桌面应用以使用完整功能。</p>
        </div>
        <WorkspacePanel v-else-if="activeView === 'workspace'"
          :workspace="workspaces.activeWorkspace" :storage="workspaces.storage" :disabled="!runtime.ready || workspaces.loading"
          :documents="knowledge.documents" :document-count="knowledge.status?.documents_total ?? 0" :ready-count="knowledge.status?.documents_ready ?? 0"
          :conversation-count="assistant.conversations.length" :run-count="research.runs.length + action.runs.length"
          @rename="renameWorkspace" @archive="archiveWorkspace" @navigate="activeView = $event" @manage="managingWorkspaces = true" />
        <KnowledgePanel v-else-if="activeView === 'knowledge'" :workspace-name="workspaces.activeWorkspace?.name ?? null" :has-workspace="Boolean(workspaces.context.workspace_id)" :has-embedding-model="models.embeddingModels.length > 0 && Boolean(models.settings.default_embedding_model_id)" />
        <WorkspaceAssistant v-else-if="activeView === 'assistant'" :workspace-name="workspaces.activeWorkspace?.name ?? null" :has-workspace="Boolean(workspaces.context.workspace_id)" :has-generation-model="models.generationModels.length > 0 && Boolean(models.settings.default_generation_model_id)" />
        <ResearchPanel v-else-if="activeView === 'research'" :workspace-name="workspaces.activeWorkspace?.name ?? null" :has-workspace="Boolean(workspaces.context.workspace_id)" @open-diagnostics="openRunDiagnostics" />
        <ActionPanel v-else-if="activeView === 'action'" :workspace-name="workspaces.activeWorkspace?.name ?? null" :has-workspace="Boolean(workspaces.context.workspace_id)" @open-diagnostics="openRunDiagnostics" />
        <MemoryPanel v-else-if="activeView === 'memory'" :workspace-name="workspaces.activeWorkspace?.name ?? null" :has-workspace="Boolean(workspaces.context.workspace_id)" />
        <ModelSettingsPanel v-else-if="activeView === 'models'" />
        <EvaluationPanel v-else-if="activeView === 'evaluation'" :workspace-name="workspaces.activeWorkspace?.name ?? null" :has-workspace="Boolean(workspaces.context.workspace_id)" @open-diagnostics="openRunDiagnostics" />
        <DiagnosticsPanel v-else-if="activeView === 'diagnostics'" />

        <p v-if="workspaces.error || models.error || knowledge.error || assistant.error || research.error || action.error || evaluation.error || memory.error" class="error global-error" role="alert">{{ workspaces.error || models.error || knowledge.error || assistant.error || research.error || action.error || evaluation.error || memory.error }}</p>
        <p v-if="runtime.error || runtime.snapshot?.last_error" class="error global-error" role="alert">{{ runtime.error || runtime.snapshot?.last_error }}</p>
        <details v-if="runtime.insideDesktop && runtime.snapshot && activeView === 'diagnostics'" class="runtime-details">
          <summary>本机服务与运行日志</summary>
          <div class="service-grid"><ServiceCard v-for="service in services" :key="service.name" :service="service" /></div>
          <div class="actions"><button type="button" :disabled="runtime.loading" @click="runtime.restart">重启服务</button><button type="button" class="secondary" @click="runtime.refreshLogs">刷新日志</button></div>
          <pre v-if="runtime.logs.length"><code>{{ runtime.logs.map((item) => '[' + item.service + '/' + item.stream + '] ' + item.line).join('\n') }}</code></pre>
        </details>
      </main>
    </div>
    <div v-if="managingWorkspaces" class="workspace-modal-backdrop" @click.self="managingWorkspaces = false" @keydown.esc="managingWorkspaces = false">
      <section ref="workspaceDialog" class="workspace-modal" @keydown="trapWorkspaceFocus" role="dialog" aria-modal="true" aria-label="管理工作区">
        <header><h2>管理工作区</h2><button class="icon-button subtle" type="button" aria-label="关闭工作区管理" @click="managingWorkspaces = false"><AppIcon name="close" /></button></header>
        <WorkspaceSidebar :workspaces="workspaces.items" :active-id="workspaces.context.workspace_id" :disabled="!runtime.ready || workspaces.loading" @select="workspaces.select" @create="createWorkspace" />
      </section>
    </div>
  </div>
</template>

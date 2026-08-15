<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, watch } from "vue";

import ServiceCard from "./components/ServiceCard.vue";
import WorkspacePanel from "./components/WorkspacePanel.vue";
import WorkspaceSidebar from "./components/WorkspaceSidebar.vue";
import { useRuntimeStore } from "./stores/runtime";
import { useWorkspaceStore } from "./stores/workspaces";

const runtime = useRuntimeStore();
const workspaces = useWorkspaceStore();

const services = computed(() => {
  if (!runtime.snapshot) return [];
  return [runtime.snapshot.api, runtime.snapshot.qdrant, runtime.snapshot.worker];
});

watch(
  () => runtime.ready,
  (ready) => {
    if (ready) void workspaces.initialize();
  },
);

onMounted(() => {
  runtime.startPolling();
  if (runtime.ready) void workspaces.initialize();
});

onBeforeUnmount(() => runtime.stopPolling());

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
      <div>
        <p class="eyebrow">NEXUS-BRAIN 2.0 · S2</p>
        <strong>Knowledge → Reasoning → Action → Evaluation</strong>
      </div>
      <div class="runtime-pill" :class="{ ready: runtime.ready }">
        <span class="dot" :class="{ ready: runtime.ready }" />
        {{ runtime.ready ? "Runtime ready" : "Runtime starting" }}
      </div>
    </header>

    <div v-if="!runtime.insideDesktop" class="browser-notice">
      Browser mode can render the Vue shell, but persistent Workspace APIs are available through the Tauri desktop runtime.
    </div>

    <div v-else class="product-layout">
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

    <p v-if="workspaces.error" class="error global-error">{{ workspaces.error }}</p>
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

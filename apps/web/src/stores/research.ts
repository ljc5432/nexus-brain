import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { localApiRequest } from "../api/localApi";
import type {
  ResearchRun,
  ResearchRunDetail,
  ResearchRunListResponse,
} from "../types/research";

const TERMINAL = new Set<ResearchRun["status"]>(["completed", "failed", "cancelled"]);

export const useResearchStore = defineStore("research", () => {
  const workspaceId = ref<string | null>(null);
  const runs = ref<ResearchRun[]>([]);
  const activeRunId = ref<string | null>(null);
  const detail = ref<ResearchRunDetail | null>(null);
  const loading = ref(false);
  const creating = ref(false);
  const controlling = ref(false);
  const error = ref<string | null>(null);
  let pollTimer: number | null = null;
  let refreshing = false;

  const activeRun = computed(
    () => detail.value?.run ?? runs.value.find((item) => item.id === activeRunId.value) ?? null,
  );
  const isActiveTerminal = computed(() => (activeRun.value ? TERMINAL.has(activeRun.value.status) : false));

  async function initialize(nextWorkspaceId: string | null): Promise<void> {
    stopPolling();
    workspaceId.value = nextWorkspaceId;
    runs.value = [];
    activeRunId.value = null;
    detail.value = null;
    error.value = null;
    if (!nextWorkspaceId) return;

    loading.value = true;
    try {
      await refreshRuns();
      if (runs.value.length > 0) await selectRun(runs.value[0].id);
      startPolling();
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function refreshRuns(): Promise<void> {
    if (!workspaceId.value) return;
    const workspace = encodeURIComponent(workspaceId.value);
    const result = await localApiRequest<ResearchRunListResponse>(
      "GET",
      `/api/v1/research-runs?workspace_id=${workspace}&limit=50`,
    );
    runs.value = result.items;
  }

  async function refreshActive(): Promise<void> {
    if (!workspaceId.value || !activeRunId.value) return;
    const workspace = encodeURIComponent(workspaceId.value);
    const run = encodeURIComponent(activeRunId.value);
    const next = await localApiRequest<ResearchRunDetail>(
      "GET",
      `/api/v1/research-runs/${run}/detail?workspace_id=${workspace}`,
    );
    detail.value = next;
    runs.value = runs.value.map((item) => (item.id === next.run.id ? next.run : item));
  }

  async function refresh(): Promise<void> {
    if (!workspaceId.value || refreshing) return;
    refreshing = true;
    try {
      await refreshRuns();
      if (activeRunId.value) {
        if (runs.value.some((item) => item.id === activeRunId.value)) {
          await refreshActive();
        } else {
          activeRunId.value = null;
          detail.value = null;
        }
      }
      if (!activeRunId.value && runs.value[0]) await selectRun(runs.value[0].id);
      error.value = null;
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      refreshing = false;
    }
  }

  async function selectRun(runId: string): Promise<void> {
    if (!workspaceId.value) return;
    activeRunId.value = runId;
    error.value = null;
    try {
      await refreshActive();
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    }
  }

  async function create(
    query: string,
    conversationId: string,
    generationModelId: string | null,
  ): Promise<ResearchRun> {
    if (!workspaceId.value) throw new Error("Select a workspace before starting Research.");
    const text = query.trim();
    if (!text) throw new Error("Enter a research question.");

    creating.value = true;
    error.value = null;
    try {
      const run = await localApiRequest<ResearchRun>("POST", "/api/v1/research-runs", {
        workspace_id: workspaceId.value,
        conversation_id: conversationId,
        query: text,
        generation_model_id: generationModelId,
        contract_version: 2,
      });
      runs.value = [run, ...runs.value.filter((item) => item.id !== run.id)];
      activeRunId.value = run.id;
      await refreshActive();
      startPolling();
      return run;
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
      throw reason;
    } finally {
      creating.value = false;
    }
  }

  async function control(action: "pause" | "resume" | "cancel"): Promise<void> {
    if (!workspaceId.value || !activeRunId.value || controlling.value) return;
    controlling.value = true;
    error.value = null;
    try {
      const workspace = encodeURIComponent(workspaceId.value);
      const runId = encodeURIComponent(activeRunId.value);
      const run = await localApiRequest<ResearchRun>(
        "POST",
        `/api/v1/research-runs/${runId}/${action}?workspace_id=${workspace}`,
      );
      runs.value = runs.value.map((item) => (item.id === run.id ? run : item));
      await refreshActive();
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
      throw reason;
    } finally {
      controlling.value = false;
    }
  }

  function startPolling(): void {
    stopPolling();
    if (!workspaceId.value) return;
    pollTimer = window.setInterval(() => void refresh(), 1400);
  }

  function stopPolling(): void {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  return {
    workspaceId,
    runs,
    activeRunId,
    detail,
    activeRun,
    isActiveTerminal,
    loading,
    creating,
    controlling,
    error,
    initialize,
    refresh,
    selectRun,
    create,
    control,
    startPolling,
    stopPolling,
  };
});

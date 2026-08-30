import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { localApiRequest } from "../api/localApi";
import type {
  ActionApproval,
  ActionRun,
  ActionRunDetail,
  ApprovalDecision,
  ToolDescriptor,
} from "../types/action";

const TERMINAL = new Set<ActionRun["status"]>(["completed", "failed", "cancelled"]);

export const useActionStore = defineStore("action", () => {
  const workspaceId = ref<string | null>(null);
  const tools = ref<ToolDescriptor[]>([]);
  const runs = ref<ActionRun[]>([]);
  const activeRunId = ref<string | null>(null);
  const detail = ref<ActionRunDetail | null>(null);
  const loading = ref(false);
  const creating = ref(false);
  const controlling = ref(false);
  const error = ref<string | null>(null);
  let pollTimer: number | null = null;
  let refreshing = false;

  const activeRun = computed(
    () => detail.value?.run ?? runs.value.find((item) => item.id === activeRunId.value) ?? null,
  );
  const pendingApprovals = computed(
    () => detail.value?.approvals.filter((item) => item.status === "pending") ?? [],
  );
  const isActiveTerminal = computed(() =>
    activeRun.value ? TERMINAL.has(activeRun.value.status) : false,
  );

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
      await Promise.all([refreshTools(), refreshRuns()]);
      if (runs.value[0]) await selectRun(runs.value[0].id);
      startPolling();
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function refreshTools(): Promise<void> {
    tools.value = await localApiRequest<ToolDescriptor[]>("GET", "/api/v1/tools");
  }

  async function refreshRuns(): Promise<void> {
    if (!workspaceId.value) return;
    const workspace = encodeURIComponent(workspaceId.value);
    runs.value = await localApiRequest<ActionRun[]>(
      "GET",
      `/api/v1/action-runs?workspace_id=${workspace}&limit=50`,
    );
  }

  async function refreshActive(): Promise<void> {
    if (!workspaceId.value || !activeRunId.value) return;
    const workspace = encodeURIComponent(workspaceId.value);
    const runId = encodeURIComponent(activeRunId.value);
    const next = await localApiRequest<ActionRunDetail>(
      "GET",
      `/api/v1/action-runs/${runId}/detail?workspace_id=${workspace}`,
    );
    detail.value = next;
    runs.value = runs.value.map((item) => (item.id === next.run.id ? next.run : item));
  }

  async function refresh(): Promise<void> {
    if (!workspaceId.value || refreshing) return;
    refreshing = true;
    try {
      await refreshRuns();
      if (activeRunId.value && runs.value.some((item) => item.id === activeRunId.value)) {
        await refreshActive();
      } else if (activeRunId.value) {
        activeRunId.value = null;
        detail.value = null;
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
    activeRunId.value = runId;
    error.value = null;
    try {
      await refreshActive();
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    }
  }

  async function create(goal: string, generationModelId: string | null): Promise<ActionRun> {
    if (!workspaceId.value) throw new Error("Select a workspace before starting ActionGraph.");
    const text = goal.trim();
    if (!text) throw new Error("Enter an action goal.");

    creating.value = true;
    error.value = null;
    try {
      const run = await localApiRequest<ActionRun>("POST", "/api/v1/action-runs", {
        workspace_id: workspaceId.value,
        goal: text,
        generation_model_id: generationModelId,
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

  async function cancel(): Promise<void> {
    if (!workspaceId.value || !activeRunId.value || controlling.value) return;
    controlling.value = true;
    error.value = null;
    try {
      const workspace = encodeURIComponent(workspaceId.value);
      const runId = encodeURIComponent(activeRunId.value);
      const run = await localApiRequest<ActionRun>(
        "POST",
        `/api/v1/action-runs/${runId}/cancel?workspace_id=${workspace}`,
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

  async function resolveApproval(
    approvalId: string,
    decision: ApprovalDecision,
    argumentsValue?: Record<string, unknown>,
  ): Promise<ActionApproval> {
    if (!workspaceId.value || controlling.value) throw new Error("Action control is unavailable.");
    controlling.value = true;
    error.value = null;
    try {
      const workspace = encodeURIComponent(workspaceId.value);
      const approval = encodeURIComponent(approvalId);
      const result = await localApiRequest<ActionApproval>(
        "POST",
        `/api/v1/action-approvals/${approval}/resolve?workspace_id=${workspace}`,
        { decision, arguments: argumentsValue ?? null },
      );
      await refreshActive();
      return result;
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
    pollTimer = window.setInterval(() => void refresh(), 1200);
  }

  function stopPolling(): void {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  return {
    workspaceId,
    tools,
    runs,
    activeRunId,
    detail,
    activeRun,
    pendingApprovals,
    isActiveTerminal,
    loading,
    creating,
    controlling,
    error,
    initialize,
    refresh,
    selectRun,
    create,
    cancel,
    resolveApproval,
    startPolling,
    stopPolling,
  };
});

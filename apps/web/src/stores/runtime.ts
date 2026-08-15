import { invoke, isTauri } from "@tauri-apps/api/core";
import { defineStore } from "pinia";
import { computed, ref } from "vue";

import type { RuntimeLogLine, RuntimeSnapshot } from "../types/runtime";

const POLL_INTERVAL_MS = 750;

export const useRuntimeStore = defineStore("runtime", () => {
  const snapshot = ref<RuntimeSnapshot | null>(null);
  const logs = ref<RuntimeLogLine[]>([]);
  const loading = ref(false);
  const error = ref<string | null>(null);
  let timer: ReturnType<typeof setInterval> | null = null;

  const insideDesktop = isTauri();
  const ready = computed(() => snapshot.value?.overall_ready ?? false);

  async function refresh(): Promise<void> {
    if (!insideDesktop) return;
    try {
      snapshot.value = await invoke<RuntimeSnapshot>("runtime_snapshot");
      error.value = null;
    } catch (reason) {
      error.value = String(reason);
    }
  }

  async function refreshLogs(): Promise<void> {
    if (!insideDesktop) return;
    logs.value = await invoke<RuntimeLogLine[]>("runtime_logs");
  }

  async function restart(): Promise<void> {
    if (!insideDesktop || loading.value) return;
    loading.value = true;
    error.value = null;
    try {
      snapshot.value = await invoke<RuntimeSnapshot>("runtime_restart");
      await refreshLogs();
    } catch (reason) {
      error.value = String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function completeFirstRun(): Promise<void> {
    if (!insideDesktop) return;
    snapshot.value = await invoke<RuntimeSnapshot>("complete_first_run");
  }

  function startPolling(): void {
    if (!insideDesktop || timer !== null) return;
    void refresh();
    timer = setInterval(() => void refresh(), POLL_INTERVAL_MS);
  }

  function stopPolling(): void {
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  }


  return {
    snapshot,
    logs,
    loading,
    error,
    insideDesktop,
    ready,
    refresh,
    refreshLogs,
    restart,
    completeFirstRun,
    startPolling,
    stopPolling,
  };
});

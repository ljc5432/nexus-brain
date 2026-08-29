import { defineStore } from "pinia";
import { ref } from "vue";

import { localApiRequest } from "../api/localApi";
import type { DiagnosticsExport, DiagnosticsSnapshot } from "../types/diagnostics";
import type { RuntimeLogLine, RuntimeSnapshot } from "../types/runtime";

export const useDiagnosticsStore = defineStore("diagnostics", () => {
  const snapshot = ref<DiagnosticsSnapshot | null>(null);
  const loading = ref(false);
  const exporting = ref(false);
  const error = ref<string | null>(null);
  const lastExport = ref<DiagnosticsExport | null>(null);
  const focusRunId = ref<string | null>(null);

  async function refresh(): Promise<void> {
    if (loading.value) return;
    loading.value = true;
    error.value = null;
    try {
      const query = new URLSearchParams({ event_limit: "700" });
      if (focusRunId.value) query.set("correlation_id", focusRunId.value);
      snapshot.value = await localApiRequest<DiagnosticsSnapshot>(
        "GET",
        `/api/v1/diagnostics/snapshot?${query.toString()}`,
      );
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function exportBundle(
    runtimeSnapshot: RuntimeSnapshot | null,
    runtimeLogs: RuntimeLogLine[],
  ): Promise<void> {
    if (exporting.value) return;
    exporting.value = true;
    error.value = null;
    try {
      lastExport.value = await localApiRequest<DiagnosticsExport>(
        "POST",
        "/api/v1/diagnostics/export",
        {
          runtime_snapshot: runtimeSnapshot,
          runtime_logs: runtimeLogs.slice(-300),
        },
      );
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      exporting.value = false;
    }
  }

  function focusRun(runId: string): void {
    focusRunId.value = runId;
  }

  function clearFocusRun(): void {
    focusRunId.value = null;
  }

  return {
    snapshot,
    loading,
    exporting,
    error,
    lastExport,
    focusRunId,
    refresh,
    exportBundle,
    focusRun,
    clearFocusRun,
  };
});

import { defineStore } from "pinia";
import { ref } from "vue";

import { localApiRequest } from "../api/localApi";
import type {
  MemoryCandidateRead,
  MemoryOverviewRead,
  MemoryRead,
  MemoryScopeType,
  MemoryType,
  ThreadSummaryRead,
} from "../types/memory";

export const useMemoryStore = defineStore("memory", () => {
  const workspaceId = ref<string | null>(null);
  const memories = ref<MemoryRead[]>([]);
  const pendingCandidates = ref<MemoryCandidateRead[]>([]);
  const summaries = ref<ThreadSummaryRead[]>([]);
  const rollupTurnInterval = ref(5);
  const loading = ref(false);
  const error = ref<string | null>(null);

  async function initialize(nextWorkspaceId: string | null): Promise<void> {
    workspaceId.value = nextWorkspaceId;
    error.value = null;
    if (!nextWorkspaceId) {
      memories.value = [];
      pendingCandidates.value = [];
      summaries.value = [];
      return;
    }
    await refresh();
  }

  async function refresh(): Promise<void> {
    if (!workspaceId.value) return;
    loading.value = true;
    error.value = null;
    try {
      const overview = await localApiRequest<MemoryOverviewRead>(
        "GET",
        `/api/v1/memory/overview?workspace_id=${encodeURIComponent(workspaceId.value)}`,
      );
      memories.value = overview.memories;
      pendingCandidates.value = overview.pending_candidates;
      summaries.value = overview.recent_thread_summaries;
      rollupTurnInterval.value = overview.rollup_turn_interval;
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function confirmCandidate(
    candidateId: string,
    content: string,
    memoryType: MemoryType,
    scopeType: MemoryScopeType,
  ): Promise<void> {
    if (!workspaceId.value) return;
    await localApiRequest<MemoryRead>("POST", `/api/v1/memory/candidates/${candidateId}/confirm`, {
      workspace_id: workspaceId.value,
      content,
      memory_type: memoryType,
      scope_type: scopeType,
    });
    await refresh();
  }

  async function rejectCandidate(candidateId: string): Promise<void> {
    if (!workspaceId.value) return;
    await localApiRequest<void>("POST", `/api/v1/memory/candidates/${candidateId}/reject`, {
      workspace_id: workspaceId.value,
    });
    await refresh();
  }

  async function updateMemory(
    memoryId: string,
    content: string,
    memoryType: MemoryType,
    scopeType: MemoryScopeType,
  ): Promise<void> {
    if (!workspaceId.value) return;
    await localApiRequest<MemoryRead>("PATCH", `/api/v1/memory/memories/${memoryId}`, {
      workspace_id: workspaceId.value,
      content,
      memory_type: memoryType,
      scope_type: scopeType,
    });
    await refresh();
  }

  async function deleteMemory(memoryId: string): Promise<void> {
    if (!workspaceId.value) return;
    await localApiRequest<void>(
      "DELETE",
      `/api/v1/memory/memories/${memoryId}?workspace_id=${encodeURIComponent(workspaceId.value)}`,
    );
    await refresh();
  }

  return {
    workspaceId,
    memories,
    pendingCandidates,
    summaries,
    rollupTurnInterval,
    loading,
    error,
    initialize,
    refresh,
    confirmCandidate,
    rejectCandidate,
    updateMemory,
    deleteMemory,
  };
});

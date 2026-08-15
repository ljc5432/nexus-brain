import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { localApiRequest } from "../api/localApi";
import type {
  StorageStatus,
  Workspace,
  WorkspaceContext,
  WorkspaceListResponse,
} from "../types/workspace";

export const useWorkspaceStore = defineStore("workspaces", () => {
  const items = ref<Workspace[]>([]);
  const context = ref<WorkspaceContext>({ workspace_id: null, workspace: null });
  const storage = ref<StorageStatus | null>(null);
  const loading = ref(false);
  const error = ref<string | null>(null);
  let initialized = false;

  const activeWorkspace = computed(() => context.value.workspace);

  async function initialize(force = false): Promise<void> {
    if ((initialized && !force) || loading.value) return;
    loading.value = true;
    error.value = null;
    try {
      const [workspaceList, workspaceContext, storageStatus] = await Promise.all([
        localApiRequest<WorkspaceListResponse>("GET", "/api/v1/workspaces"),
        localApiRequest<WorkspaceContext>("GET", "/api/v1/workspace-context"),
        localApiRequest<StorageStatus>("GET", "/api/v1/storage/status"),
      ]);
      items.value = workspaceList.items;
      context.value = workspaceContext;
      storage.value = storageStatus;
      initialized = true;
    } catch (reason) {
      error.value = String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function create(name: string, description: string | null): Promise<void> {
    error.value = null;
    try {
      const workspace = await localApiRequest<Workspace>("POST", "/api/v1/workspaces", {
        name,
        description,
      });
      items.value = [...items.value, workspace];

      // The API auto-selects only the first workspace; refreshing context keeps the frontend rule-free.
      context.value = await localApiRequest<WorkspaceContext>("GET", "/api/v1/workspace-context");
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
      throw reason;
    }
  }

  async function select(workspaceId: string): Promise<void> {
    context.value = await localApiRequest<WorkspaceContext>("PUT", "/api/v1/workspace-context", {
      workspace_id: workspaceId,
    });
  }

  async function rename(workspaceId: string, name: string): Promise<void> {
    const updated = await localApiRequest<Workspace>("PATCH", `/api/v1/workspaces/${workspaceId}`, {
      name,
    });
    items.value = items.value.map((item) => (item.id === updated.id ? updated : item));
    if (context.value.workspace_id === updated.id) {
      context.value = { workspace_id: updated.id, workspace: updated };
    }
  }

  async function archive(workspaceId: string): Promise<void> {
    await localApiRequest<Workspace>("POST", `/api/v1/workspaces/${workspaceId}/archive`);
    await initialize(true);
  }

  return {
    items,
    context,
    storage,
    loading,
    error,
    activeWorkspace,
    initialize,
    create,
    select,
    rename,
    archive,
  };
});

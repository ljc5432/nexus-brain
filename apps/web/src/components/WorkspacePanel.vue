<script setup lang="ts">
import { ref, watch } from "vue";

import type { StorageStatus, Workspace } from "../types/workspace";

const props = defineProps<{
  workspace: Workspace | null;
  storage: StorageStatus | null;
  disabled?: boolean;
}>();

const emit = defineEmits<{
  rename: [workspaceId: string, name: string];
  archive: [workspaceId: string];
}>();

const editing = ref(false);
const draftName = ref("");

watch(
  () => props.workspace,
  (workspace) => {
    draftName.value = workspace?.name ?? "";
    editing.value = false;
  },
  { immediate: true },
);

function saveName(): void {
  if (!props.workspace) return;
  const cleaned = draftName.value.trim();
  if (!cleaned) return;
  emit("rename", props.workspace.id, cleaned);
  editing.value = false;
}
</script>

<template>
  <section class="workspace-panel">
    <template v-if="workspace">
      <p class="eyebrow">ACTIVE WORKSPACE</p>
      <div class="workspace-title-row">
        <div v-if="!editing">
          <h1>{{ workspace.name }}</h1>
          <p class="subtitle compact">{{ workspace.description || "No description yet." }}</p>
        </div>
        <form v-else class="rename-form" @submit.prevent="saveName">
          <input v-model="draftName" maxlength="80" autofocus />
          <button type="submit" class="small" :disabled="!draftName.trim() || disabled">Save</button>
          <button type="button" class="secondary small" @click="editing = false">Cancel</button>
        </form>
        <button v-if="!editing" type="button" class="secondary small" :disabled="disabled" @click="editing = true">
          Rename
        </button>
      </div>

      <div class="placeholder-grid">
        <article><span>Knowledge</span><strong>Reserved for S4</strong></article>
        <article><span>Agent Chat</span><strong>Reserved for S3/S5</strong></article>
        <article><span>Evaluation</span><strong>Reserved for S10</strong></article>
      </div>

      <div class="danger-zone">
        <div>
          <strong>Archive workspace</strong>
          <p>Soft archive keeps the row and future related data recoverable.</p>
        </div>
        <button type="button" class="danger small" :disabled="disabled" @click="emit('archive', workspace.id)">
          Archive
        </button>
      </div>
    </template>

    <div v-else class="empty-workspace">
      <p class="eyebrow">S2 · PERSISTENT WORKSPACE</p>
      <h1>Create the first workspace.</h1>
      <p class="subtitle compact">
        Workspaces are the top-level isolation boundary for future knowledge, chats, runs, memories and artifacts.
      </p>
    </div>

    <section v-if="storage" class="storage-card">
      <div><span>SQLite</span><strong>{{ storage.ready ? "ready" : "not ready" }}</strong></div>
      <div><span>Journal</span><strong>{{ storage.journal_mode.toUpperCase() }}</strong></div>
      <div><span>Foreign keys</span><strong>{{ storage.foreign_keys ? "ON" : "OFF" }}</strong></div>
      <div><span>Migration</span><strong>{{ storage.migration_revision || "unknown" }}</strong></div>
      <p>{{ storage.database_path }}</p>
    </section>
  </section>
</template>

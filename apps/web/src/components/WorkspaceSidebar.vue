<script setup lang="ts">
import { ref } from "vue";

import type { Workspace } from "../types/workspace";

const props = defineProps<{
  workspaces: Workspace[];
  activeId: string | null;
  disabled?: boolean;
}>();

const emit = defineEmits<{
  select: [workspaceId: string];
  create: [name: string, description: string | null];
}>();

const showCreate = ref(false);
const name = ref("");
const description = ref("");

function submit(): void {
  const cleaned = name.value.trim();
  if (!cleaned || props.disabled) return;
  emit("create", cleaned, description.value.trim() || null);
  name.value = "";
  description.value = "";
  showCreate.value = false;
}
</script>

<template>
  <aside class="workspace-sidebar">
    <div class="sidebar-head">
      <div>
        <p class="eyebrow">WORKSPACES</p>
        <strong>Local contexts</strong>
      </div>
      <button class="icon-button" type="button" :disabled="disabled" @click="showCreate = !showCreate">
        +
      </button>
    </div>

    <form v-if="showCreate" class="create-form" @submit.prevent="submit">
      <input v-model="name" maxlength="80" placeholder="Workspace name" autofocus />
      <textarea v-model="description" maxlength="500" rows="2" placeholder="Optional description" />
      <div class="form-actions">
        <button type="button" class="secondary small" @click="showCreate = false">Cancel</button>
        <button type="submit" class="small" :disabled="!name.trim() || disabled">Create</button>
      </div>
    </form>

    <div v-if="workspaces.length" class="workspace-list">
      <button
        v-for="workspace in workspaces"
        :key="workspace.id"
        type="button"
        class="workspace-item"
        :class="{ active: workspace.id === activeId }"
        :disabled="disabled"
        @click="emit('select', workspace.id)"
      >
        <span>{{ workspace.name }}</span>
        <small>{{ workspace.description || "No description" }}</small>
      </button>
    </div>
    <p v-else class="empty-copy">Create your first workspace to establish the product context.</p>
  </aside>
</template>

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
        <p class="eyebrow">工作区</p>
        <strong>项目空间</strong>
      </div>
      <button aria-label="新建工作区" class="icon-button" type="button" :disabled="disabled" @click="showCreate = !showCreate">
        +
      </button>
    </div>

    <form v-if="showCreate" class="create-form" @submit.prevent="submit">
      <input aria-label="新工作区名称" v-model="name" maxlength="80" placeholder="工作区名称" autofocus />
      <textarea aria-label="工作区描述" v-model="description" maxlength="500" rows="2" placeholder="添加简短描述（可选）" />
      <div class="form-actions">
        <button type="button" class="secondary small" @click="showCreate = false">取消</button>
        <button type="submit" class="small" :disabled="!name.trim() || disabled">创建</button>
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
        <small>{{ workspace.description || "暂无描述" }}</small>
      </button>
    </div>
    <p v-else class="empty-copy">创建一个工作区，开始整理项目资料。</p>
  </aside>
</template>

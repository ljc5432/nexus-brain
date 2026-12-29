<script setup lang="ts">
import { computed, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import type { StorageStatus, Workspace } from "../types/workspace";
import type { KnowledgeDocument } from "../types/knowledge";

const props = defineProps<{
  workspace: Workspace | null; storage: StorageStatus | null; disabled?: boolean;
  documents: KnowledgeDocument[]; documentCount: number; readyCount: number; conversationCount: number; runCount: number;
}>();
const emit = defineEmits<{
  rename: [workspaceId: string, name: string]; archive: [workspaceId: string];
  navigate: [view: "knowledge" | "assistant" | "research" | "action"]; manage: [];
}>();
const editing = ref(false);
const draftName = ref("");
const recentDocuments = computed(() => [...props.documents].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 4));
watch(() => props.workspace, (workspace) => { draftName.value = workspace?.name ?? ""; editing.value = false; }, { immediate: true });
function saveName(): void {
  const name = draftName.value.trim();
  if (!props.workspace || !name) return;
  emit("rename", props.workspace.id, name); editing.value = false;
}
function archive(): void {
  if (props.workspace && window.confirm("归档后该工作区将从列表中隐藏，相关数据会保留。确定归档吗？")) emit("archive", props.workspace.id);
}
function date(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric" }).format(new Date(value));
}
const shortcuts = [
  { view: "knowledge", icon: "book", label: "整理知识", text: "导入文档，构建可检索的资料库", tone: "blue" },
  { view: "assistant", icon: "chat", label: "开始提问", text: "基于文档获得带引用的回答", tone: "violet" },
  { view: "research", icon: "research", label: "深入研究", text: "拆解问题，梳理证据与结论", tone: "amber" },
  { view: "action", icon: "action", label: "创建行动", text: "将目标转成可追踪的任务", tone: "green" },
] as const;
</script>

<template>
  <section class="overview-page">
    <div class="page-heading">
      <div><p class="eyebrow">YOUR KNOWLEDGE, CONNECTED</p><h1>{{ workspace?.name || "让知识，开始连接。" }}</h1><p class="page-description">{{ workspace?.description || "为一个项目建立工作区，从资料整理走向思考与行动。" }}</p></div>
      <button type="button" class="secondary" @click="emit('manage')"><AppIcon name="folder" :size="16" />管理工作区</button>
    </div>
    <template v-if="workspace">
      <div class="overview-stats">
        <article><span>知识文档<AppIcon name="book" :size="17" /></span><strong>{{ documentCount }}<small>篇</small></strong><p>{{ readyCount }} 篇已就绪，可用于检索</p></article>
        <article><span>工作区会话<AppIcon name="chat" :size="17" /></span><strong>{{ conversationCount }}<small>个</small></strong><p>围绕资料持续思考</p></article>
        <article><span>研究与行动<AppIcon name="action" :size="17" /></span><strong>{{ runCount }}<small>项</small></strong><p>已加载的研究与行动记录</p></article>
      </div>
      <div class="section-heading-row"><div><h2>从这里开始</h2><p class="muted">让资料成为有据可查的答案，再迈出下一步。</p></div><span class="section-kicker">WORKFLOW</span></div>
      <div class="quick-actions">
        <button v-for="item in shortcuts" :key="item.view" type="button" class="quick-action" @click="emit('navigate', item.view)">
          <span class="feature-icon" :class="item.tone"><AppIcon :name="item.icon" :size="21" /></span>
          <strong>{{ item.label }}<AppIcon name="arrow" :size="16" /></strong><p>{{ item.text }}</p>
        </button>
      </div>
      <div class="overview-bottom-grid">
        <section class="recent-documents surface-card">
          <div class="section-heading-row"><h2>最近更新的文档</h2><button type="button" class="text-button" @click="emit('navigate', 'knowledge')">全部文档<AppIcon name="arrow" :size="15" /></button></div>
          <div v-if="recentDocuments.length" class="recent-list">
            <button v-for="document in recentDocuments" :key="document.id" type="button" class="recent-document" @click="emit('navigate', 'knowledge')">
              <span class="file-type-icon" :class="document.original_filename.split('.').pop()?.toLowerCase()"><AppIcon name="file" :size="19" /></span>
              <span class="recent-document-name"><strong>{{ document.title }}</strong><small>{{ document.original_filename }}</small></span>
              <span class="status-chip" :class="document.status">{{ document.status === 'ready' ? '已就绪' : document.status === 'failed' ? '处理失败' : '处理中' }}</span>
              <time :datetime="document.updated_at">{{ date(document.updated_at) }}</time>
            </button>
          </div>
          <div v-else class="overview-empty"><AppIcon name="book" :size="28" /><p>知识库还没有资料</p><button type="button" class="text-button" @click="emit('navigate', 'knowledge')">导入第一篇文档 →</button></div>
        </section>
        <section class="evidence-note surface-card">
          <span class="section-kicker">BUILT ON EVIDENCE</span><h2>每个答案，都有来处。</h2><p>文档被解析为可检索的片段，回答关联到具体来源。你可以回到原始材料，核对每一条依据。</p>
          <ol class="evidence-steps"><li><span>01</span>整理资料</li><li><span>02</span>检索与思考</li><li><span>03</span>回看证据</li></ol>
          <button type="button" class="text-button" @click="emit('navigate', 'assistant')">打开智能问答<AppIcon name="arrow" :size="15" /></button>
        </section>
      </div>
      <details class="workspace-settings">
        <summary>工作区设置</summary>
        <div class="workspace-setting-row"><div><strong>工作区名称</strong><p class="muted">为当前项目设置一个容易辨认的名称。</p></div><button v-if="!editing" type="button" class="secondary small" :disabled="disabled" @click="editing = true">重命名</button></div>
        <form v-if="editing" class="rename-form" @submit.prevent="saveName"><input v-model="draftName" maxlength="80" aria-label="工作区名称" /><button type="submit" class="small" :disabled="!draftName.trim() || disabled">保存</button><button type="button" class="secondary small" @click="editing = false">取消</button></form>
        <div class="workspace-setting-row"><div><strong>归档工作区</strong><p class="muted">隐藏当前工作区，保留已有数据。</p></div><button type="button" class="danger small" :disabled="disabled" @click="archive">归档</button></div>
        <p v-if="storage" class="storage-summary">本地存储 {{ storage.ready ? '已就绪' : '尚未就绪' }} · SQLite {{ storage.journal_mode.toUpperCase() }}</p>
      </details>
    </template>
    <div v-else class="first-workspace"><span class="feature-icon blue"><AppIcon name="folder" :size="28" /></span><h2>为下一个想法，留一个空间。</h2><p class="muted">用工作区组织文档、问答、研究和行动记录。</p><button type="button" @click="emit('manage')"><AppIcon name="plus" :size="16" />创建工作区</button></div>
  </section>
</template>

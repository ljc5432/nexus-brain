<script setup lang="ts">
import { computed, ref } from "vue";

import AppIcon from "./AppIcon.vue";
import DocumentInspectorPanel from "./DocumentInspector.vue";
import { useKnowledgeStore } from "../stores/knowledge";
import type { DocumentInspector, KnowledgeDocument } from "../types/knowledge";

const props = defineProps<{
  workspaceName: string | null;
  hasWorkspace: boolean;
  hasEmbeddingModel: boolean;
}>();

const knowledge = useKnowledgeStore();
const fileInput = ref<HTMLInputElement | null>(null);
const selectedFile = ref<File | null>(null);
const inspectorOpen = ref(false);
const inspectorLoading = ref(false);
const inspectorData = ref<DocumentInspector | null>(null);
const inspectorError = ref<string | null>(null);

const maxUploadMb = computed(() => {
  const bytes = knowledge.uploadPolicy?.max_upload_bytes ?? 20 * 1024 * 1024;
  return Math.round((bytes / 1024 / 1024) * 10) / 10;
});

function chooseFile(event: Event): void {
  const target = event.target as HTMLInputElement;
  selectedFile.value = target.files?.[0] ?? null;
}

async function upload(): Promise<void> {
  if (!selectedFile.value) return;
  try {
    await knowledge.upload(selectedFile.value);
    selectedFile.value = null;
    if (fileInput.value) fileInput.value.value = "";
  } catch {
    // Store owns the user-facing error state.
  }
}

async function remove(document: KnowledgeDocument): Promise<void> {
  if (!window.confirm(`确定从当前知识库移除“${document.title}”吗？`)) return;
  try {
    await knowledge.remove(document.id);
  } catch (reason) {
    knowledge.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function retryDocument(documentId: string): Promise<void> {
  const job = knowledge.latestJobByDocument.get(documentId);
  if (!job || job.status !== "failed") return;
  try {
    await knowledge.retry(job.id);
  } catch (reason) {
    knowledge.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function inspectDocument(documentId: string): Promise<void> {
  inspectorOpen.value = true;
  inspectorLoading.value = true;
  inspectorData.value = null;
  inspectorError.value = null;
  try {
    inspectorData.value = await knowledge.inspect(documentId);
  } catch (reason) {
    inspectorError.value = reason instanceof Error ? reason.message : String(reason);
  } finally {
    inspectorLoading.value = false;
  }
}

function closeInspector(): void {
  inspectorOpen.value = false;
}

function statusLabel(document: KnowledgeDocument): string {
  const job = knowledge.latestJobByDocument.get(document.id);
  if (job && (job.status === "running" || job.status === "pending")) {
    return `${job.stage} · ${job.progress}%`;
  }
  return ({ ready: "已就绪", failed: "处理失败", pending: "等待处理", processing: "处理中", delete_pending: "正在移除", archived: "已归档" } as Record<string, string>)[document.status] ?? document.status;
}

const query = ref("");
const statusFilter = ref("all");
const sortOrder = ref("updated");
const filteredDocuments = computed(() => {
  const needle = query.value.trim().toLocaleLowerCase();
  return knowledge.documents.filter((document) => {
    const matchesQuery = (document.title + " " + document.original_filename).toLocaleLowerCase().includes(needle);
    const matchesStatus = statusFilter.value === "all" || document.status === statusFilter.value ||
      (statusFilter.value === "processing" && ["pending", "delete_pending"].includes(document.status));
    return matchesQuery && matchesStatus;
  }).sort((a, b) => sortOrder.value === "name" ? a.title.localeCompare(b.title, "zh-CN") : b.updated_at.localeCompare(a.updated_at));
});
function formatSize(bytes: number): string {
  return bytes < 1024 * 1024 ? Math.max(1, Math.round(bytes / 1024)) + " KB" : (bytes / 1024 / 1024).toFixed(1) + " MB";
}
function formatDate(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric" }).format(new Date(value));
}
function fileType(document: KnowledgeDocument): string { return document.original_filename.split(".").pop()?.toUpperCase() ?? "FILE"; }

</script>



<template>
  <section class="knowledge-panel">
    <div class="page-heading">
      <div><p class="eyebrow">KNOWLEDGE LIBRARY</p><h1>把资料，变成知识。</h1><p class="page-description">{{ workspaceName || '选择一个工作区' }} 的项目资料，在这里统一整理、检索与追溯。</p></div>
      <button type="button" class="secondary" :disabled="knowledge.loading" @click="knowledge.refresh"><AppIcon name="refresh" :size="16" />刷新</button>
    </div>
    <div v-if="!hasWorkspace" class="empty-state">请先选择或创建工作区，再导入资料。</div>
    <template v-else>
      <div v-if="!hasEmbeddingModel" class="warning-banner">请先在「模型设置」中配置默认向量模型，再导入文档。未配置模型的任务可以在配置完成后重试。</div>
      <div class="knowledge-stats">
        <div><span>全部文档</span><strong>{{ knowledge.status?.documents_total ?? 0 }}</strong><small>当前工作区的资料</small></div>
        <div><span><i class="stat-dot green" />已就绪</span><strong>{{ knowledge.status?.documents_ready ?? 0 }}</strong><small>可以用于检索与问答</small></div>
        <div><span><i class="stat-dot blue" />处理中</span><strong>{{ (knowledge.status?.jobs_running ?? 0) + (knowledge.status?.jobs_pending ?? 0) }}</strong><small>等待或正在构建索引</small></div>
        <div><span><i class="stat-dot amber" />处理失败</span><strong>{{ knowledge.status?.jobs_failed ?? 0 }}</strong><small>可查看原因并重试</small></div>
      </div>
      <section class="upload-card">
        <span class="upload-icon"><AppIcon name="upload" :size="24" /></span>
        <div class="upload-copy"><strong>{{ selectedFile ? selectedFile.name : '为知识库添加一份资料' }}</strong><p>{{ selectedFile ? formatSize(selectedFile.size) + ' · 准备导入' : '支持 TXT、Markdown、PDF、DOCX、XLSX，单个文件不超过 ' + maxUploadMb + ' MB。' }}</p></div>
        <input id="knowledge-file" ref="fileInput" class="visually-hidden" aria-label="选择要导入的文档" type="file" accept=".txt,.md,.pdf,.docx,.xlsx" @change="chooseFile" />
        <button type="button" class="secondary" :disabled="knowledge.uploading" @click="fileInput?.click()">选择文件</button>
        <button type="button" :disabled="!selectedFile || knowledge.uploading || !hasEmbeddingModel" @click="upload"><AppIcon name="plus" :size="16" />{{ knowledge.uploading ? '正在导入…' : '导入文档' }}</button>
      </section>
      <section class="library-section surface-card">
        <div class="library-toolbar">
          <div class="library-title"><h2>全部资料</h2><span>{{ knowledge.documents.length }}</span></div>
          <div class="library-controls">
            <label class="search-input"><AppIcon name="search" :size="16" /><input v-model="query" type="search" placeholder="搜索文档…" aria-label="搜索文档" /></label>
            <select v-model="statusFilter" aria-label="筛选文档状态"><option value="all">全部状态</option><option value="ready">已就绪</option><option value="processing">处理中</option><option value="failed">处理失败</option></select>
            <select v-model="sortOrder" aria-label="文档排序"><option value="updated">最近更新</option><option value="name">按名称排序</option></select>
          </div>
        </div>
        <div v-if="filteredDocuments.length" class="document-table">
          <div class="document-table-head"><span>文档名称</span><span>状态</span><span>知识片段</span><span>更新时间</span><span>操作</span></div>
          <article v-for="document in filteredDocuments" :key="document.id" class="document-row">
            <div class="document-identity">
              <span class="file-type-icon" :class="fileType(document).toLowerCase()"><AppIcon name="file" :size="20" /><small>{{ fileType(document) }}</small></span>
              <div><button type="button" class="document-title-button" :disabled="['pending', 'delete_pending'].includes(document.status)" @click="inspectDocument(document.id)">{{ document.title }}</button><p>{{ fileType(document) }}<span>·</span>{{ formatSize(document.file_size) }}<template v-if="document.embedding_dimensions"><span>·</span>{{ document.embedding_dimensions }} 维</template></p></div>
            </div>
            <span class="status-chip" :class="document.status">{{ statusLabel(document) }}</span>
            <span class="document-chunk-count">{{ document.chunk_count }}<small> 个片段</small></span>
            <time class="document-date" :datetime="document.updated_at">{{ formatDate(document.updated_at) }}</time>
            <div class="document-row-actions"><button type="button" class="secondary small" :disabled="['pending', 'delete_pending'].includes(document.status)" @click="inspectDocument(document.id)">查看</button><button v-if="knowledge.latestJobByDocument.get(document.id)?.status === 'failed'" type="button" class="secondary small" @click="retryDocument(document.id)">重试</button><button type="button" class="text-button remove-document" :disabled="['pending', 'processing', 'delete_pending'].includes(document.status)" :aria-label="'移除文档 ' + document.title" @click="remove(document)">移除</button></div>
            <p v-if="knowledge.latestJobByDocument.get(document.id)?.error_message" class="inline-error document-row-error">{{ knowledge.latestJobByDocument.get(document.id)?.error_message }}</p>
          </article>
        </div>
        <div v-else class="library-empty"><AppIcon :name="query || statusFilter !== 'all' ? 'search' : 'book'" :size="32" /><h3>{{ knowledge.documents.length ? '没有找到匹配的文档' : '从第一份资料开始' }}</h3><p>{{ knowledge.documents.length ? '换个关键词或筛选条件试试。' : '导入一份文档，随后即可查看解析结果、检索片段并开始提问。' }}</p><button v-if="query || statusFilter !== 'all'" type="button" class="secondary small" @click="query = ''; statusFilter = 'all'">清除筛选</button></div>
        <footer class="library-footer"><span>显示 {{ filteredDocuments.length }} / {{ knowledge.documents.length }} 篇文档</span><span><AppIcon name="shield" :size="13" />资料按工作区隔离</span></footer>
      </section>
    </template>
    <p v-if="knowledge.error" class="error" role="alert">{{ knowledge.error }}</p>
    <DocumentInspectorPanel :open="inspectorOpen" :loading="inspectorLoading" :inspector="inspectorData" :error="inspectorError" @close="closeInspector" />
  </section>
</template>

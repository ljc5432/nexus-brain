<script setup lang="ts">
import { computed, ref } from "vue";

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
  if (!window.confirm(`Remove “${document.title}” from this workspace knowledge base?`)) return;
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
  if (!job) return document.status;
  if (job.status === "running" || job.status === "pending") {
    return `${job.stage} · ${job.progress}%`;
  }
  return document.status;
}
</script>

<template>
  <section class="knowledge-panel">
    <div class="panel-heading">
      <div>
        <p class="eyebrow">KNOWLEDGE INGESTION</p>
        <h2>{{ workspaceName || "No active workspace" }}</h2>
        <p class="muted">TXT, Markdown, advanced PDF, DOCX and XLSX → Document IR → chunks → embeddings → Qdrant.</p>
      </div>
      <button type="button" class="secondary" :disabled="knowledge.loading" @click="knowledge.refresh">
        Refresh
      </button>
    </div>

    <div v-if="!hasWorkspace" class="empty-state">
      Select or create a workspace before importing knowledge.
    </div>

    <template v-else>
      <div v-if="!hasEmbeddingModel" class="warning-banner">
        Configure a default embedding model in Models before importing documents. Jobs without one will fail safely and can be retried.
      </div>

      <div class="knowledge-stats">
        <div><strong>{{ knowledge.status?.documents_total ?? 0 }}</strong><span>Documents</span></div>
        <div><strong>{{ knowledge.status?.documents_ready ?? 0 }}</strong><span>Ready</span></div>
        <div><strong>{{ knowledge.status?.jobs_running ?? 0 }}</strong><span>Running</span></div>
        <div><strong>{{ knowledge.status?.jobs_failed ?? 0 }}</strong><span>Failed jobs</span></div>
      </div>

      <div class="upload-card">
        <div>
          <strong>Import a document</strong>
          <p class="muted">Allowed: .txt, .md, .pdf, .docx, .xlsx · max {{ maxUploadMb }} MB</p>
        </div>
        <input ref="fileInput" type="file" accept=".txt,.md,.pdf,.docx,.xlsx,text/plain,text/markdown,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" @change="chooseFile" />
        <button type="button" :disabled="!selectedFile || knowledge.uploading" @click="upload">
          {{ knowledge.uploading ? "Uploading…" : "Upload & ingest" }}
        </button>
      </div>

      <div v-if="knowledge.documents.length" class="document-list">
        <article v-for="document in knowledge.documents" :key="document.id" class="document-card">
          <div class="document-main">
            <div>
              <strong>{{ document.title }}</strong>
              <p>{{ document.original_filename }}</p>
            </div>
            <span class="status-chip" :class="document.status">{{ statusLabel(document) }}</span>
          </div>
          <div class="document-meta">
            <span>{{ Math.max(1, Math.round(document.file_size / 1024)) }} KB</span>
            <span>{{ document.chunk_count }} chunks</span>
            <span v-if="document.embedding_dimensions">{{ document.embedding_dimensions }}D</span>
          </div>
          <div v-if="knowledge.latestJobByDocument.get(document.id)?.error_message" class="inline-error">
            {{ knowledge.latestJobByDocument.get(document.id)?.error_message }}
          </div>
          <div class="document-actions">
            <button
              v-if="!['pending', 'delete_pending'].includes(document.status)"
              type="button"
              class="secondary small"
              @click="inspectDocument(document.id)"
            >
              Inspect
            </button>
            <button
              v-if="knowledge.latestJobByDocument.get(document.id)?.status === 'failed'"
              type="button"
              class="secondary small"
              @click="retryDocument(document.id)"
            >
              Retry
            </button>
            <button
              type="button"
              class="danger small"
              :disabled="['pending', 'processing', 'delete_pending'].includes(document.status)"
              @click="remove(document)"
            >
              Remove
            </button>
          </div>
        </article>
      </div>
      <div v-else class="empty-state">No documents have been imported into this workspace yet.</div>
    </template>

    <p v-if="knowledge.error" class="error">{{ knowledge.error }}</p>

    <DocumentInspectorPanel
      :open="inspectorOpen"
      :loading="inspectorLoading"
      :inspector="inspectorData"
      :error="inspectorError"
      @close="closeInspector"
    />
  </section>
</template>

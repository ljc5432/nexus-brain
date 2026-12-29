import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { localApiRequest, localApiUpload } from "../api/localApi";
import type {
  DocumentInspector,
  DocumentListResponse,
  IngestionJob,
  IngestionJobListResponse,
  KnowledgeDocument,
  KnowledgeStatus,
  RetrievalResponse,
  UploadPolicy,
  UploadResponse,
} from "../types/knowledge";

export const useKnowledgeStore = defineStore("knowledge", () => {
  const documents = ref<KnowledgeDocument[]>([]);
  const jobs = ref<IngestionJob[]>([]);
  const status = ref<KnowledgeStatus | null>(null);
  const uploadPolicy = ref<UploadPolicy | null>(null);
  const workspaceId = ref<string | null>(null);
  const loading = ref(false);
  const uploading = ref(false);
  const error = ref<string | null>(null);
  let generation = 0;
  let pollTimer: number | null = null;

  const latestJobByDocument = computed(() => {
    const mapping = new Map<string, IngestionJob>();
    for (const job of jobs.value) {
      if (!mapping.has(job.document_id)) mapping.set(job.document_id, job);
    }
    return mapping;
  });

  async function initialize(nextWorkspaceId: string | null): Promise<void> {
    stopPolling();
    generation += 1;
    loading.value = false;
    workspaceId.value = nextWorkspaceId;
    documents.value = [];
    jobs.value = [];
    status.value = null;
    error.value = null;
    if (!nextWorkspaceId) return;
    await refresh();
    startPolling();
  }

  async function refresh(): Promise<void> {
    if (!workspaceId.value || loading.value) return;
    const refreshGeneration = generation;
    loading.value = true;
    try {
      const id = encodeURIComponent(workspaceId.value);
      const [documentList, jobList, knowledgeStatus, policy] = await Promise.all([
        localApiRequest<DocumentListResponse>("GET", `/api/v1/documents?workspace_id=${id}`),
        localApiRequest<IngestionJobListResponse>(
          "GET",
          `/api/v1/ingestion-jobs?workspace_id=${id}`,
        ),
        localApiRequest<KnowledgeStatus>("GET", `/api/v1/knowledge/status?workspace_id=${id}`),
        uploadPolicy.value
          ? Promise.resolve(uploadPolicy.value)
          : localApiRequest<UploadPolicy>("GET", "/api/v1/knowledge/upload-policy"),
      ]);
      if (refreshGeneration !== generation) return;
      documents.value = documentList.items;
      jobs.value = jobList.items;
      status.value = knowledgeStatus;
      uploadPolicy.value = policy;
      error.value = null;
    } catch (reason) {
      if (refreshGeneration !== generation) return;
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      if (refreshGeneration === generation) loading.value = false;
    }
  }

  async function upload(file: File): Promise<void> {
    if (!workspaceId.value) throw new Error("Select a workspace before uploading a document.");
    if (uploadPolicy.value && file.size > uploadPolicy.value.max_upload_bytes) {
      throw new Error("The selected file exceeds the local upload size limit.");
    }
    if (uploading.value) throw new Error("Wait for the current upload to finish.");
    uploading.value = true;
    error.value = null;
    try {
      const result = await localApiUpload<UploadResponse>(
        "/api/v1/documents/upload",
        workspaceId.value,
        file,
      );
      documents.value = [result.document, ...documents.value];
      jobs.value = [result.job, ...jobs.value];
      await refresh();
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
      throw reason;
    } finally {
      uploading.value = false;
    }
  }

  async function remove(documentId: string): Promise<void> {
    const job = await localApiRequest<IngestionJob>("DELETE", `/api/v1/documents/${documentId}`);
    jobs.value = [job, ...jobs.value];
    await refresh();
  }

  async function retry(jobId: string): Promise<void> {
    const job = await localApiRequest<IngestionJob>("POST", `/api/v1/ingestion-jobs/${jobId}/retry`);
    jobs.value = jobs.value.map((item) => (item.id === job.id ? job : item));
    await refresh();
  }

  async function inspect(documentId: string): Promise<DocumentInspector> {
    return localApiRequest<DocumentInspector>(
      "GET",
      `/api/v1/documents/${encodeURIComponent(documentId)}/inspector`,
    );
  }

  async function retrieve(query: string, topK = 5): Promise<RetrievalResponse> {
    if (!workspaceId.value) throw new Error("Select a workspace before running retrieval.");
    return localApiRequest<RetrievalResponse>("POST", "/api/v1/retrieval/query", {
      workspace_id: workspaceId.value,
      query,
      top_k: topK,
    });
  }

  function startPolling(): void {
    stopPolling();
    pollTimer = window.setInterval(() => void refresh(), 1500);
  }

  function stopPolling(): void {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  return {
    documents,
    jobs,
    status,
    uploadPolicy,
    workspaceId,
    loading,
    uploading,
    error,
    latestJobByDocument,
    initialize,
    refresh,
    upload,
    remove,
    retry,
    inspect,
    retrieve,
    startPolling,
    stopPolling,
  };
});

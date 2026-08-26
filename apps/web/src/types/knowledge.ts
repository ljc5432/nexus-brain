export type DocumentStatus =
  | "pending"
  | "processing"
  | "ready"
  | "failed"
  | "delete_pending"
  | "archived";

export type JobStatus = "pending" | "running" | "succeeded" | "failed";

export interface KnowledgeDocument {
  id: string;
  workspace_id: string;
  title: string;
  original_filename: string;
  media_type: string;
  content_hash: string;
  file_size: number;
  status: DocumentStatus;
  chunk_count: number;
  embedding_model_id: string | null;
  qdrant_collection: string | null;
  embedding_dimensions: number | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface IngestionJob {
  id: string;
  workspace_id: string;
  document_id: string;
  job_type: "ingest" | "delete";
  status: JobStatus;
  stage: string;
  attempts: number;
  max_attempts: number;
  progress: number;
  error_code: string | null;
  error_message: string | null;
  available_at: string;
  locked_at: string | null;
  lock_owner: string | null;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  completed_at: string | null;
}

export interface DocumentListResponse {
  items: KnowledgeDocument[];
}

export interface IngestionJobListResponse {
  items: IngestionJob[];
}

export interface KnowledgeStatus {
  workspace_id: string;
  documents_total: number;
  documents_ready: number;
  jobs_pending: number;
  jobs_running: number;
  jobs_failed: number;
  default_embedding_model_id: string | null;
}

export interface UploadPolicy {
  allowed_extensions: string[];
  max_upload_bytes: number;
}

export interface UploadResponse {
  document: KnowledgeDocument;
  job: IngestionJob;
}

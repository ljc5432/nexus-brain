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

export type ElementKind =
  | "heading"
  | "paragraph"
  | "list_item"
  | "code"
  | "table"
  | "formula"
  | "image"
  | "chart";

export interface BoundingBox {
  left: number;
  top: number;
  right: number;
  bottom: number;
  coord_origin: string | null;
}

export interface SourceLocation {
  page: number | null;
  start_line: number | null;
  end_line: number | null;
  sheet: string | null;
  cell_range: string | null;
  bbox: BoundingBox | null;
}

export interface TablePayload {
  caption: string | null;
  headers: string[];
  rows: string[][];
}

export interface FormulaPayload {
  latex: string | null;
  mathml: string | null;
  omml: string | null;
  source_text: string | null;
}

export interface ImagePayload {
  asset_ref: string | null;
  caption: string | null;
  description: string | null;
}

export interface DocumentElement {
  id: string;
  kind: ElementKind;
  order: number;
  text: string | null;
  level: number | null;
  location: SourceLocation;
  table: TablePayload | null;
  formula: FormulaPayload | null;
  image: ImagePayload | null;
  metadata: Record<string, string | number | boolean | null>;
}

export interface DocumentIR {
  schema_version: string;
  parser_id: string;
  source_filename: string;
  media_type: string;
  title: string | null;
  elements: DocumentElement[];
  metadata: Record<string, string | number | boolean | null>;
}

export interface InspectorChunkProvenance {
  element_ids: string[];
  element_orders: number[];
  element_kinds: ElementKind[];
  pages: number[];
  sheets: string[];
  cell_ranges: string[];
  start_line: number | null;
  end_line: number | null;
  heading_path: string[];
  context_element_ids: string[];
  parent_key: string;
  split_element: boolean;
}

export interface InspectorChunk {
  index: number;
  text: string;
  char_count: number;
  content_hash: string;
  provenance: InspectorChunkProvenance;
}

export interface InspectorParent {
  key: string;
  heading_path: string[];
  element_ids: string[];
  text: string;
}

export interface InspectorChunkPlan {
  schema_version: string;
  strategy_id: string;
  target_size_chars: number;
  overlap_chars: number;
  parents: InspectorParent[];
  chunks: InspectorChunk[];
  quality: {
    chunk_count: number;
    average_chars: number;
    min_chars: number;
    max_chars: number;
    oversized_rate: number;
    undersized_rate: number;
    duplicate_chunk_ratio: number;
    source_element_coverage: number;
    heading_context_coverage: number;
    split_element_count: number;
    atomic_split_count: number;
    heuristic_score: number;
    warnings: string[];
  };
}

export interface QualityWarning {
  code: string;
  severity: "info" | "warning" | "error";
  message: string;
}

export interface IngestionQualityReport {
  schema_version: string;
  status: "pass" | "warning" | "fail";
  parsing: {
    success: boolean;
    parser_id: string;
    document_ir_schema: string;
    parsing_ms: number | null;
    element_count: number;
    page_count: number;
    sheet_count: number;
    searchable_chars: number;
    reading_order_consistent: boolean;
  };
  coverage: {
    element_counts: Record<string, number>;
    text_coverage: number;
    table_coverage: number;
    formula_coverage: number;
    image_coverage: number;
  };
  ocr: {
    used: boolean;
    strategy: string | null;
  };
  chunking: {
    strategy_id: string;
    chunking_ms: number | null;
    chunk_count: number;
    average_chars: number;
    min_chars: number;
    max_chars: number;
    oversized_rate: number;
    undersized_rate: number;
    duplicate_chunk_ratio: number;
    source_element_coverage: number;
    heading_context_coverage: number;
    split_element_count: number;
    atomic_split_count: number;
    heuristic_score: number;
  };
  warnings: QualityWarning[];
}

export interface DocumentInspectorOverview {
  document_id: string;
  workspace_id: string;
  title: string;
  original_filename: string;
  media_type: string;
  status: DocumentStatus;
  parser_id: string;
  document_ir_schema: string;
  chunk_plan_schema: string;
  chunk_strategy: string;
  chunk_count: number;
  indexed_chunk_count: number;
  embedding_model_id: string | null;
  embedding_dimensions: number | null;
  page_count: number;
  sheet_count: number;
  ocr_used: boolean;
  ingestion_duration_ms: number | null;
}

export interface DocumentInspector {
  overview: DocumentInspectorOverview;
  structure: DocumentIR;
  chunk_plan: InspectorChunkPlan;
  quality: IngestionQualityReport;
}

export interface RetrievalHit {
  chunk_id: string;
  document_id: string;
  workspace_id: string;
  chunk_index: number;
  text: string;
  char_count: number;
  pages: number[];
  sheets: string[];
  cell_ranges: string[];
  heading_path: string[];
  element_ids: string[];
  parent_key: string | null;
  dense_score: number | null;
  lexical_score: number | null;
  dense_rank: number | null;
  lexical_rank: number | null;
  fusion_score: number;
  rerank_score: number;
  final_rank: number;
}

export interface RetrievalContextPassage {
  primary_chunk_id: string;
  chunk_ids: string[];
  document_id: string;
  pages: number[];
  sheets: string[];
  heading_path: string[];
  parent_key: string | null;
  text: string;
  char_count: number;
}

export interface RetrievalResponse {
  query: string;
  workspace_id: string;
  hits: RetrievalHit[];
  context: {
    passages: RetrievalContextPassage[];
    total_chars: number;
    truncated: boolean;
  };
  trace: {
    strategy_id: string;
    reranker_id: string;
    dense_candidates: number;
    lexical_candidates: number;
    fused_candidates: number;
    final_candidates: number;
    dense_ms: number;
    lexical_ms: number;
    fusion_ms: number;
    rerank_ms: number;
    context_ms: number;
    total_ms: number;
    dense_error_code: string | null;
    warnings: string[];
  };
}

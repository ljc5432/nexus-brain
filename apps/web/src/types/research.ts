export type ResearchRunStatus =
  | "pending"
  | "running"
  | "paused"
  | "completed"
  | "failed"
  | "cancelled";

export type ResearchStepStatus = "pending" | "running" | "completed" | "failed" | "cancelled";
export type ResearchSubQuestionStatus = ResearchStepStatus;
export type ResearchClaimClassification =
  | "evidence_backed"
  | "inference"
  | "insufficient_evidence";
export type ResearchEvidenceRelation = "support" | "conflict";

export interface ResearchRun {
  id: string;
  workspace_id: string;
  conversation_id: string;
  query: string;
  status: ResearchRunStatus;
  current_step: string | null;
  pause_requested: boolean;
  cancel_requested: boolean;
  generation_model_id: string | null;
  scope_json: string | null;
  planning_completed_at: string | null;
  evidence_completed_at: string | null;
  ledger_completed_at: string | null;
  report_requested: boolean;
  synthesis_completed_at: string | null;
  report_completed_at: string | null;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  completed_at: string | null;
}

export interface ResearchRunListResponse {
  items: ResearchRun[];
}

export interface ResearchStep {
  id: string;
  run_id: string;
  step_key: string;
  status: ResearchStepStatus;
  attempt_no: number;
  started_at: string | null;
  completed_at: string | null;
  error_code: string | null;
  metadata_json: string | null;
}

export interface ResearchSubQuestion {
  id: string;
  run_id: string;
  ordinal: number;
  question: string;
  purpose: string | null;
  retrieval_query: string | null;
  status: ResearchSubQuestionStatus;
  retrieval_trace_json: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchEvidence {
  id: string;
  run_id: string;
  workspace_id: string;
  document_id: string;
  document_title_snapshot: string;
  chunk_id: string;
  chunk_index: number;
  page: number | null;
  element_id: string | null;
  parent_key: string | null;
  excerpt: string;
  normalized_fingerprint: string;
  source_metadata_json: string | null;
  created_at: string;
}

export interface ResearchEvidenceLink {
  id: string;
  sub_question_id: string;
  evidence_id: string;
  final_rank: number | null;
  dense_score: number | null;
  lexical_score: number | null;
  fusion_score: number | null;
  rerank_score: number | null;
}

export interface ResearchClaimEvidence {
  evidence_id: string;
  relation: ResearchEvidenceRelation;
}

export interface ResearchClaim {
  id: string;
  run_id: string;
  ordinal: number;
  claim: string;
  classification: ResearchClaimClassification;
  evidence: ResearchClaimEvidence[];
  created_at: string;
}

export interface ResearchReport {
  id: string;
  run_id: string;
  executive_summary: string;
  findings_json: string;
  conflicts_uncertainty: string;
  conclusion: string;
  report_markdown: string;
  citation_validation_json: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchRunDetail {
  run: ResearchRun;
  steps: ResearchStep[];
  sub_questions: ResearchSubQuestion[];
  evidence: ResearchEvidence[];
  evidence_links: ResearchEvidenceLink[];
  claims: ResearchClaim[];
  report: ResearchReport | null;
}

export interface ResearchScope {
  goal: string;
  constraints: string[];
  success_criteria: string[];
}

export interface ResearchRetrievalRuntimeTrace {
  strategy_id?: string;
  reranker_id?: string;
  dense_candidates?: number;
  lexical_candidates?: number;
  fused_candidates?: number;
  final_candidates?: number;
  dense_ms?: number;
  lexical_ms?: number;
  fusion_ms?: number;
  rerank_ms?: number;
  context_ms?: number;
  total_ms?: number;
  dense_error_code?: string | null;
  warnings?: string[];
}

export interface ResearchRetrievalTrace {
  top_k?: number;
  retrieval_query?: string;
  hit_ids?: string[];
  evidence_ids?: string[];
  trace?: ResearchRetrievalRuntimeTrace;
}

export interface ResearchStepMetadata {
  fallback?: boolean;
  reason?: string;
  hit_count?: number;
  evidence_count?: number;
  created_count?: number;
  reused_count?: number;
  merged_count?: number;
}

export interface ResearchCitationSource {
  label: string;
  evidence_id: string;
  document_id: string;
  document_title: string;
  chunk_id: string;
  chunk_index: number;
  page: number | null;
  element_id: string | null;
}

export interface ResearchCitationValidation {
  status: string;
  validator: string;
  cited_claim_count: number;
  source_count: number;
  sources: ResearchCitationSource[];
}

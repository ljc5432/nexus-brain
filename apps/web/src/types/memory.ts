export type MemoryType = "preference" | "working_context" | "goal" | "decision";
export type MemoryScopeType = "user_global" | "workspace";

export interface ThreadSummaryRead {
  id: string;
  conversation_id: string;
  workspace_id: string;
  summary: string;
  covered_until_message_id: string;
  covered_turn_count: number;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface MemoryCandidateRead {
  id: string;
  workspace_id: string;
  conversation_id: string;
  source_message_id: string;
  memory_type: MemoryType;
  scope_type: MemoryScopeType;
  content: string;
  confidence: number;
  reason: string;
  status: "pending" | "confirmed" | "rejected";
  confirmed_memory_id: string | null;
  created_at: string;
  reviewed_at: string | null;
}

export interface MemoryRead {
  id: string;
  memory_type: MemoryType;
  scope_type: MemoryScopeType;
  scope_id: string | null;
  content: string;
  source_conversation_id: string | null;
  source_message_id: string | null;
  confidence: number;
  confirmed_at: string;
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
  supersedes_id: string | null;
  superseded_by: string | null;
}

export interface MemoryOverviewRead {
  workspace_id: string;
  rollup_turn_interval: number;
  memories: MemoryRead[];
  pending_candidates: MemoryCandidateRead[];
  recent_thread_summaries: ThreadSummaryRead[];
}

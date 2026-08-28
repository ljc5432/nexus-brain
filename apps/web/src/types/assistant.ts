export type AssistantMode = "knowledge_only" | "knowledge_plus_model";
export type MessageRole = "user" | "assistant";
export type MessageStatus = "pending" | "completed" | "failed";

export interface Conversation {
  id: string;
  workspace_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ConversationListResponse {
  items: Conversation[];
}

export interface Citation {
  id: string;
  message_id: string;
  workspace_id: string;
  document_id: string;
  document_title: string;
  chunk_id: string;
  chunk_index: number;
  ordinal: number;
  label: string;
  page: number | null;
  element_id: string | null;
  excerpt: string;
}

export interface ConversationMessage {
  id: string;
  conversation_id: string;
  workspace_id: string;
  role: MessageRole;
  status: MessageStatus;
  mode: AssistantMode;
  content: string;
  original_query: string | null;
  retrieval_query: string | null;
  generation_model_id: string | null;
  error_code: string | null;
  citations: Citation[];
  created_at: string;
  updated_at: string;
}

export interface ConversationThread {
  conversation: Conversation;
  messages: ConversationMessage[];
}

export interface QueryUnderstanding {
  original_query: string;
  retrieval_query: string;
  used_history: boolean;
  reason: string;
}

export interface AssistantRetrieval {
  query_understanding: QueryUnderstanding;
  has_workspace_evidence: boolean;
  evidence_reason: string;
  dense_candidates: number;
  lexical_candidates: number;
  fused_candidates: number;
  total_ms: number;
  warnings: string[];
}

export interface AssistantStreamEvent {
  type: "started" | "retrieval" | "delta" | "completed" | "no_evidence" | "error";
  conversation_id: string;
  user_message_id: string | null;
  assistant_message_id: string | null;
  delta: string | null;
  retrieval: AssistantRetrieval | null;
  message: ConversationMessage | null;
  code: string | null;
  message_text: string | null;
}

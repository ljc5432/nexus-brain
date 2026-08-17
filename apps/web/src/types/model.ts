export type ProviderType = "openai" | "openai_compatible";

export interface ModelProvider {
  id: string;
  name: string;
  provider_type: ProviderType;
  base_url: string;
  timeout_seconds: number;
  max_retries: number;
  requires_credential: boolean;
  enabled: boolean;
  has_credential: boolean;
}

export interface ProviderListResponse {
  items: ModelProvider[];
}

export interface ModelCapabilities {
  text_generation: boolean;
  streaming: boolean;
  embeddings: boolean;
  tools: boolean;
  structured_output: boolean;
}

export interface ModelProfile {
  id: string;
  provider_id: string;
  model_key: string;
  display_name: string | null;
  capabilities: ModelCapabilities;
  enabled: boolean;
}

export interface ModelListResponse {
  items: ModelProfile[];
}

export interface ModelSettings {
  default_generation_model_id: string | null;
  default_embedding_model_id: string | null;
}

export interface ProviderConnectivity {
  provider_id: string;
  connected: boolean;
  discovered_models: string[];
}

export interface Usage {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
}

export interface GenerationResponse {
  text: string;
  usage: Usage;
  provider_request_id: string | null;
}

export interface ModelStreamEvent {
  type: "delta" | "usage" | "completed" | "error";
  delta: string | null;
  usage: Usage | null;
  code: string | null;
  message: string | null;
}

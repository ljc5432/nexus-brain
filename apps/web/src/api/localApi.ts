import { invoke } from "@tauri-apps/api/core";

interface LocalApiResponse {
  status: number;
  body: unknown;
}

interface ErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
  };
}

export class LocalApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, body: unknown) {
    const envelope = body as ErrorEnvelope;
    super(envelope.error?.message ?? `Local API request failed with HTTP ${status}.`);
    this.name = "LocalApiError";
    this.status = status;
    this.code = envelope.error?.code ?? null;
  }
}

export async function localApiRequest<T>(
  method: "GET" | "POST" | "PUT" | "PATCH",
  path: string,
  body?: unknown,
): Promise<T> {
  // The Rust side resolves the API's dynamic loopback port. Keeping this bridge in one module
  // prevents feature stores from knowing runtime ports or depending on permissive browser CORS.
  const response = await invoke<LocalApiResponse>("local_api_request", {
    request: { method, path, body: body ?? null },
  });

  if (response.status < 200 || response.status >= 300) {
    throw new LocalApiError(response.status, response.body);
  }
  return response.body as T;
}

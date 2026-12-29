import { Channel, invoke } from "@tauri-apps/api/core";

interface LocalApiResponse {
  status: number;
  body: unknown;
  retry_after_seconds?: number | null;
}

interface ErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
  };
}

export class LocalApiError extends Error {
  readonly retryAfterSeconds: number | null;
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, body: unknown, retryAfterSeconds: number | null = null) {
    const envelope = body as ErrorEnvelope;
    super(envelope.error?.message ?? `Local API request failed with HTTP ${status}.`);
    this.name = "LocalApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
    this.code = envelope.error?.code ?? null;
  }
}

export async function localApiRequest<T>(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
): Promise<T> {
  // Rust resolves the API's dynamic loopback port and injects the ephemeral runtime token. Vue
  // never receives that token, and product stores never need CORS or hard-coded local ports.
  const response = await invoke<LocalApiResponse>("local_api_request", {
    request: { method, path, body: body ?? null },
  });

  if (response.status < 200 || response.status >= 300) {
    throw new LocalApiError(response.status, response.body, response.retry_after_seconds ?? null);
  }
  return response.body as T;
}

export async function localApiStream<T>(
  path: string,
  body: unknown,
  onEvent: (event: T) => void,
): Promise<void> {
  // Tauri Channel preserves ordered incremental events. This avoids buffering an entire model
  // response in Rust before Vue sees the first token.
  const channel = new Channel<T>();
  channel.onmessage = onEvent;
  const failure = await invoke<LocalApiResponse | null>("local_api_stream", {
    request: { method: "POST", path, body },
    onEvent: channel,
  });
  if (failure) {
    throw new LocalApiError(failure.status, failure.body, failure.retry_after_seconds ?? null);
  }
}

let uploadInFlight = false;

export async function localApiUpload<T>(
  path: string,
  workspaceId: string,
  file: File,
): Promise<T> {
  if (uploadInFlight) throw new Error("Wait for the current upload to finish.");
  uploadInFlight = true;
  try {
    const bytes = Array.from(new Uint8Array(await file.arrayBuffer()));
    const response = await invoke<LocalApiResponse>("local_api_upload", {
      request: {
        path,
        workspaceId,
        filename: file.name,
        mediaType: file.type || null,
        bytes,
      },
    });
    if (response.status < 200 || response.status >= 300) {
      throw new LocalApiError(response.status, response.body, response.retry_after_seconds ?? null);
    }
    return response.body as T;
  } finally {
    uploadInFlight = false;
  }
}

import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { LocalApiError, localApiRequest, localApiStream } from "../api/localApi";
import type {
  GenerationResponse,
  ModelCapabilities,
  ModelListResponse,
  ModelProfile,
  ModelProvider,
  ModelSettings,
  ModelStreamEvent,
  ProviderConnectivity,
  ProviderListResponse,
  ProviderType,
} from "../types/model";

interface ProviderPatch {
  name?: string;
  baseUrl?: string;
  timeoutSeconds?: number;
  maxRetries?: number;
  requiresCredential?: boolean;
  enabled?: boolean;
}

interface ModelPatch {
  displayName?: string | null;
  capabilities?: ModelCapabilities;
  enabled?: boolean;
}

function describeConnectionError(reason: unknown): string {
  if (!(reason instanceof LocalApiError)) {
    return reason instanceof Error ? reason.message : String(reason);
  }

  const context = [reason.code, `HTTP ${reason.status}`].filter(Boolean).join(" · ");
  if (reason.code === "MODEL_AUTH_FAILED") {
    return `${context}: Authentication failed. Check the API key and make sure its provider/region matches the configured Base URL.`;
  }
  if (reason.code === "MODEL_RATE_LIMITED") {
    return `${context}: The provider rate-limited the connectivity check. Try again shortly.`;
  }
  if (reason.code === "MODEL_TIMEOUT" || reason.code === "MODEL_UNAVAILABLE") {
    return `${context}: The provider could not be reached. Check the Base URL, network, and provider status.`;
  }
  return context ? `${context}: ${reason.message}` : reason.message;
}

export const useModelStore = defineStore("models", () => {
  const providers = ref<ModelProvider[]>([]);
  const models = ref<ModelProfile[]>([]);
  const settings = ref<ModelSettings>({
    default_generation_model_id: null,
    default_embedding_model_id: null,
  });
  const selectedProviderId = ref<string | null>(null);
  const connectionStatus = ref<string | null>(null);
  const testOutput = ref("");
  const loading = ref(false);
  const error = ref<string | null>(null);
  let initialized = false;

  const selectedProvider = computed(
    () => providers.value.find((item) => item.id === selectedProviderId.value) ?? null,
  );
  const selectedProviderModels = computed(() =>
    models.value.filter((item) => item.provider_id === selectedProviderId.value),
  );
  const enabledProviderIds = computed(
    () => new Set(providers.value.filter((item) => item.enabled).map((item) => item.id)),
  );
  const generationModels = computed(() =>
    models.value.filter(
      (item) =>
        item.enabled &&
        enabledProviderIds.value.has(item.provider_id) &&
        item.capabilities.text_generation,
    ),
  );
  const embeddingModels = computed(() =>
    models.value.filter(
      (item) =>
        item.enabled &&
        enabledProviderIds.value.has(item.provider_id) &&
        item.capabilities.embeddings,
    ),
  );

  async function initialize(force = false): Promise<void> {
    if ((initialized && !force) || loading.value) return;
    loading.value = true;
    error.value = null;
    try {
      const [providerList, modelList, modelSettings] = await Promise.all([
        localApiRequest<ProviderListResponse>("GET", "/api/v1/model-providers"),
        localApiRequest<ModelListResponse>("GET", "/api/v1/models"),
        localApiRequest<ModelSettings>("GET", "/api/v1/model-settings"),
      ]);
      providers.value = providerList.items;
      models.value = modelList.items;
      settings.value = modelSettings;
      if (
        !selectedProviderId.value ||
        !providers.value.some((item) => item.id === selectedProviderId.value)
      ) {
        selectedProviderId.value = providers.value[0]?.id ?? null;
      }
      initialized = true;
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  function selectProvider(providerId: string | null): void {
    if (providerId === null || providers.value.some((item) => item.id === providerId)) {
      selectedProviderId.value = providerId;
      connectionStatus.value = null;
    }
  }

  async function createProvider(payload: {
    name: string;
    providerType: ProviderType;
    baseUrl: string;
    requiresCredential: boolean;
  }): Promise<ModelProvider> {
    const provider = await localApiRequest<ModelProvider>("POST", "/api/v1/model-providers", {
      name: payload.name,
      provider_type: payload.providerType,
      base_url: payload.baseUrl,
      requires_credential: payload.requiresCredential,
    });
    providers.value = [...providers.value, provider];
    selectProvider(provider.id);
    return provider;
  }

  async function updateProvider(providerId: string, patch: ProviderPatch): Promise<void> {
    const payload: Record<string, unknown> = {};
    if (patch.name !== undefined) payload.name = patch.name;
    if (patch.baseUrl !== undefined) payload.base_url = patch.baseUrl;
    if (patch.timeoutSeconds !== undefined) payload.timeout_seconds = patch.timeoutSeconds;
    if (patch.maxRetries !== undefined) payload.max_retries = patch.maxRetries;
    if (patch.requiresCredential !== undefined) {
      payload.requires_credential = patch.requiresCredential;
    }
    if (patch.enabled !== undefined) payload.enabled = patch.enabled;

    const provider = await localApiRequest<ModelProvider>(
      "PATCH",
      `/api/v1/model-providers/${providerId}`,
      payload,
    );
    providers.value = providers.value.map((item) => (item.id === providerId ? provider : item));
  }

  async function deleteProvider(providerId: string): Promise<void> {
    await localApiRequest<null>("DELETE", `/api/v1/model-providers/${providerId}`);
    providers.value = providers.value.filter((item) => item.id !== providerId);
    if (selectedProviderId.value === providerId) {
      selectProvider(providers.value[0]?.id ?? null);
    }
  }

  async function setCredential(providerId: string, apiKey: string): Promise<void> {
    await localApiRequest("PUT", `/api/v1/model-providers/${providerId}/credential`, {
      api_key: apiKey,
    });
    // The plaintext key is intentionally not retained in Pinia after this call returns.
    providers.value = providers.value.map((item) =>
      item.id === providerId ? { ...item, has_credential: true } : item,
    );
  }

  async function deleteCredential(providerId: string): Promise<void> {
    await localApiRequest("DELETE", `/api/v1/model-providers/${providerId}/credential`);
    providers.value = providers.value.map((item) =>
      item.id === providerId ? { ...item, has_credential: false } : item,
    );
  }

  async function testConnection(providerId: string): Promise<void> {
    connectionStatus.value = "Testing provider connection…";
    try {
      const result = await localApiRequest<ProviderConnectivity>(
        "POST",
        `/api/v1/model-providers/${providerId}/test`,
      );
      connectionStatus.value = `Connected · ${result.discovered_models.length} model(s) discovered`;
    } catch (reason) {
      connectionStatus.value = describeConnectionError(reason);
      throw reason;
    }
  }

  async function registerModel(
    providerId: string,
    modelKey: string,
    capabilities: ModelCapabilities,
  ): Promise<void> {
    const model = await localApiRequest<ModelProfile>("POST", "/api/v1/models", {
      provider_id: providerId,
      model_key: modelKey,
      display_name: modelKey,
      capabilities,
    });
    models.value = [...models.value, model];
  }

  async function updateModel(modelId: string, patch: ModelPatch): Promise<void> {
    const payload: Record<string, unknown> = {};
    if (patch.displayName !== undefined) payload.display_name = patch.displayName;
    if (patch.capabilities !== undefined) payload.capabilities = patch.capabilities;
    if (patch.enabled !== undefined) payload.enabled = patch.enabled;

    const model = await localApiRequest<ModelProfile>("PATCH", `/api/v1/models/${modelId}`, payload);
    models.value = models.value.map((item) => (item.id === modelId ? model : item));
  }

  async function deleteModel(modelId: string): Promise<void> {
    await localApiRequest<null>("DELETE", `/api/v1/models/${modelId}`);
    models.value = models.value.filter((item) => item.id !== modelId);
    if (settings.value.default_generation_model_id === modelId) {
      settings.value.default_generation_model_id = null;
    }
    if (settings.value.default_embedding_model_id === modelId) {
      settings.value.default_embedding_model_id = null;
    }
  }

  async function updateDefaults(
    generationModelId: string | null,
    embeddingModelId: string | null,
  ): Promise<void> {
    settings.value = await localApiRequest<ModelSettings>("PUT", "/api/v1/model-settings", {
      default_generation_model_id: generationModelId,
      default_embedding_model_id: embeddingModelId,
    });
  }

  async function generate(modelId: string, input: string): Promise<void> {
    testOutput.value = "";
    const response = await localApiRequest<GenerationResponse>(
      "POST",
      "/api/v1/model-gateway/generate",
      { model_id: modelId, input },
    );
    testOutput.value = response.text;
  }

  async function streamGenerate(modelId: string, input: string): Promise<void> {
    testOutput.value = "";
    await localApiStream<ModelStreamEvent>(
      "/api/v1/model-gateway/stream",
      { model_id: modelId, input },
      (event) => {
        if (event.type === "delta" && event.delta) testOutput.value += event.delta;
        if (event.type === "error") {
          error.value = event.message ?? event.code ?? "Model stream failed.";
        }
      },
    );
  }

  return {
    providers,
    models,
    settings,
    selectedProviderId,
    selectedProvider,
    selectedProviderModels,
    generationModels,
    embeddingModels,
    connectionStatus,
    testOutput,
    loading,
    error,
    initialize,
    selectProvider,
    createProvider,
    updateProvider,
    deleteProvider,
    setCredential,
    deleteCredential,
    testConnection,
    registerModel,
    updateModel,
    deleteModel,
    updateDefaults,
    generate,
    streamGenerate,
  };
});

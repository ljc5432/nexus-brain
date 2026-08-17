import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { localApiRequest, localApiStream } from "../api/localApi";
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
  const generationModels = computed(() =>
    models.value.filter((item) => item.enabled && item.capabilities.text_generation),
  );
  const embeddingModels = computed(() =>
    models.value.filter((item) => item.enabled && item.capabilities.embeddings),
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
      if (!selectedProviderId.value || !providers.value.some((item) => item.id === selectedProviderId.value)) {
        selectedProviderId.value = providers.value[0]?.id ?? null;
      }
      initialized = true;
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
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
    selectedProviderId.value = provider.id;
    return provider;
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
      connectionStatus.value = reason instanceof Error ? reason.message : String(reason);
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
    createProvider,
    setCredential,
    deleteCredential,
    testConnection,
    registerModel,
    updateDefaults,
    generate,
    streamGenerate,
  };
});

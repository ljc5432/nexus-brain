<script setup lang="ts">
import { computed, ref, watch } from "vue";

import { useModelStore } from "../stores/models";
import type { ModelCapabilities, ModelProfile, ProviderType } from "../types/model";

const models = useModelStore();

const providerName = ref("");
const providerType = ref<ProviderType>("openai");
const baseUrl = ref("https://api.openai.com");
const requiresCredential = ref(true);
const credential = ref("");
const modelKey = ref("");
const testPrompt = ref("Reply with a short confirmation that the model gateway is working.");
const generationDefault = ref<string | null>(null);
const embeddingDefault = ref<string | null>(null);

const editProviderName = ref("");
const editProviderBaseUrl = ref("");
const editProviderTimeout = ref(60);
const editProviderRetries = ref(2);
const editProviderRequiresCredential = ref(true);
const editProviderEnabled = ref(true);
const modelDisplayNames = ref<Record<string, string>>({});
const modelEnabled = ref<Record<string, boolean>>({});

const capabilities = ref<ModelCapabilities>({
  text_generation: true,
  streaming: true,
  embeddings: false,
  tools: false,
  structured_output: false,
});

const selectedProvider = computed(() => models.selectedProvider);
const canDeleteSelectedProvider = computed(
  () => Boolean(selectedProvider.value) && models.selectedProviderModels.length === 0,
);

watch(
  () => models.settings.default_generation_model_id,
  (value) => {
    generationDefault.value = value;
  },
  { immediate: true },
);

watch(
  () => models.settings.default_embedding_model_id,
  (value) => {
    embeddingDefault.value = value;
  },
  { immediate: true },
);

watch(
  selectedProvider,
  (provider) => {
    // Never carry a partially typed credential from one provider to another.
    credential.value = "";
    models.connectionStatus = null;
    if (!provider) {
      editProviderName.value = "";
      editProviderBaseUrl.value = "";
      editProviderTimeout.value = 60;
      editProviderRetries.value = 2;
      editProviderRequiresCredential.value = true;
      editProviderEnabled.value = true;
      return;
    }
    editProviderName.value = provider.name;
    editProviderBaseUrl.value = provider.base_url;
    editProviderTimeout.value = provider.timeout_seconds;
    editProviderRetries.value = provider.max_retries;
    editProviderRequiresCredential.value = provider.requires_credential;
    editProviderEnabled.value = provider.enabled;
  },
  { immediate: true },
);

watch(
  () => models.selectedProviderModels,
  (items) => {
    const names: Record<string, string> = {};
    const enabled: Record<string, boolean> = {};
    for (const model of items) {
      names[model.id] = model.display_name ?? model.model_key;
      enabled[model.id] = model.enabled;
    }
    modelDisplayNames.value = names;
    modelEnabled.value = enabled;
  },
  { immediate: true },
);


function selectProviderFromEvent(event: Event): void {
  const value = (event.target as HTMLSelectElement).value;
  models.selectProvider(value || null);
}

function syncProviderDefaults(): void {
  if (providerType.value === "openai") {
    baseUrl.value = "https://api.openai.com";
    requiresCredential.value = true;
  }
}

async function addProvider(): Promise<void> {
  try {
    await models.createProvider({
      name: providerName.value,
      providerType: providerType.value,
      baseUrl: baseUrl.value,
      requiresCredential: requiresCredential.value,
    });
    providerName.value = "";
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function saveProvider(): Promise<void> {
  const provider = selectedProvider.value;
  if (!provider) return;
  models.error = null;
  try {
    await models.updateProvider(provider.id, {
      name: editProviderName.value,
      baseUrl: editProviderBaseUrl.value,
      timeoutSeconds: editProviderTimeout.value,
      maxRetries: editProviderRetries.value,
      requiresCredential: editProviderRequiresCredential.value,
      enabled: editProviderEnabled.value,
    });
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function deleteProvider(): Promise<void> {
  const provider = selectedProvider.value;
  if (!provider || !canDeleteSelectedProvider.value) return;
  const confirmed = window.confirm(
    `Remove provider "${provider.name}"? Its stored credential will also be removed.`,
  );
  if (!confirmed) return;
  models.error = null;
  try {
    await models.deleteProvider(provider.id);
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function saveCredential(): Promise<void> {
  const provider = selectedProvider.value;
  if (!provider || !credential.value) return;
  const pending = credential.value;
  credential.value = "";
  try {
    await models.setCredential(provider.id, pending);
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function removeCredential(): Promise<void> {
  const provider = selectedProvider.value;
  if (!provider) return;
  try {
    await models.deleteCredential(provider.id);
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function testConnection(): Promise<void> {
  const provider = selectedProvider.value;
  if (!provider) return;
  models.error = null;
  try {
    await models.testConnection(provider.id);
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function addModel(): Promise<void> {
  const provider = selectedProvider.value;
  if (!provider || !modelKey.value) return;
  try {
    await models.registerModel(provider.id, modelKey.value, capabilities.value);
    modelKey.value = "";
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function saveModel(model: ModelProfile): Promise<void> {
  models.error = null;
  try {
    await models.updateModel(model.id, {
      displayName: modelDisplayNames.value[model.id] ?? model.model_key,
      enabled: modelEnabled.value[model.id] ?? model.enabled,
    });
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function deleteModel(model: ModelProfile): Promise<void> {
  const confirmed = window.confirm(
    `Remove model "${model.display_name || model.model_key}"? Default bindings that point to it will be cleared.`,
  );
  if (!confirmed) return;
  models.error = null;
  try {
    await models.deleteModel(model.id);
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function saveDefaults(): Promise<void> {
  try {
    await models.updateDefaults(generationDefault.value, embeddingDefault.value);
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}

async function runGeneration(streaming: boolean): Promise<void> {
  const modelId = generationDefault.value ?? models.settings.default_generation_model_id;
  if (!modelId || !testPrompt.value.trim()) return;
  models.error = null;
  try {
    if (streaming) await models.streamGenerate(modelId, testPrompt.value);
    else await models.generate(modelId, testPrompt.value);
  } catch (reason) {
    models.error = reason instanceof Error ? reason.message : String(reason);
  }
}
</script>

<template>
  <section class="settings-layout">
    <aside class="settings-sidebar panel-card">
      <div class="section-heading">
        <div>
          <p class="eyebrow">MODEL PROVIDERS</p>
          <h2>Gateway</h2>
        </div>
      </div>

      <label v-if="models.providers.length" class="provider-picker">
        Active provider
        <select
          :value="models.selectedProviderId ?? ''"
          @change="selectProviderFromEvent"
        >
          <option v-for="provider in models.providers" :key="provider.id" :value="provider.id">
            {{ provider.name }}
          </option>
        </select>
      </label>

      <button
        v-for="provider in models.providers"
        :key="provider.id"
        type="button"
        class="provider-row"
        :class="{ active: provider.id === models.selectedProviderId }"
        @click="models.selectProvider(provider.id)"
      >
        <span>{{ provider.name }}</span>
        <small>
          {{
            !provider.enabled
              ? "disabled"
              : provider.has_credential || !provider.requires_credential
                ? "ready"
                : "key needed"
          }}
        </small>
      </button>

      <div class="compact-form">
        <p class="eyebrow">ADD PROVIDER</p>
        <input v-model="providerName" placeholder="Provider name" maxlength="80" />
        <select v-model="providerType" @change="syncProviderDefaults">
          <option value="openai">OpenAI</option>
          <option value="openai_compatible">OpenAI-compatible</option>
        </select>
        <input v-model="baseUrl" placeholder="https://…" />
        <label v-if="providerType === 'openai_compatible'" class="check-row">
          <input v-model="requiresCredential" type="checkbox" /> Requires credential
        </label>
        <button type="button" :disabled="!providerName || !baseUrl" @click="addProvider">
          Add provider
        </button>
      </div>
    </aside>

    <div class="settings-main">
      <div v-if="!selectedProvider" class="panel-card empty-state">
        Add or select a provider to configure the S3 model gateway.
      </div>

      <template v-else>
        <section class="panel-card">
          <div class="section-heading">
            <div>
              <p class="eyebrow">PROVIDER</p>
              <h2>{{ selectedProvider.name }}</h2>
            </div>
            <span class="status-badge">{{ selectedProvider.provider_type }}</span>
          </div>

          <div class="provider-editor-grid">
            <label>
              Display name
              <input v-model="editProviderName" maxlength="80" />
            </label>
            <label>
              Base URL
              <input v-model="editProviderBaseUrl" />
            </label>
            <label>
              Timeout (seconds)
              <input v-model.number="editProviderTimeout" type="number" min="5" max="300" />
            </label>
            <label>
              Retries
              <input v-model.number="editProviderRetries" type="number" min="0" max="5" />
            </label>
          </div>
          <div class="management-actions">
            <label v-if="selectedProvider.provider_type === 'openai_compatible'" class="check-row">
              <input v-model="editProviderRequiresCredential" type="checkbox" /> Requires credential
            </label>
            <label class="check-row">
              <input v-model="editProviderEnabled" type="checkbox" /> Enabled
            </label>
            <button type="button" @click="saveProvider">Save provider</button>
            <button
              type="button"
              class="danger secondary"
              :disabled="!canDeleteSelectedProvider"
              @click="deleteProvider"
            >
              Remove provider
            </button>
          </div>
          <p v-if="!canDeleteSelectedProvider" class="muted">
            Remove all registered models before deleting this provider.
          </p>

          <div v-if="selectedProvider.requires_credential" class="credential-row">
            <input
              v-model="credential"
              type="password"
              autocomplete="off"
              placeholder="Enter a new API key"
            />
            <button type="button" :disabled="!credential" @click="saveCredential">Save securely</button>
            <button
              v-if="selectedProvider.has_credential"
              type="button"
              class="secondary"
              @click="removeCredential"
            >
              Remove key
            </button>
          </div>
          <p class="muted">
            Credential:
            {{ selectedProvider.has_credential ? "stored in OS credential store" : "not stored" }}
          </p>
          <button type="button" class="secondary" @click="testConnection">Test connection</button>
          <p v-if="models.connectionStatus" class="muted">{{ models.connectionStatus }}</p>
        </section>

        <section class="panel-card">
          <div class="section-heading">
            <div>
              <p class="eyebrow">MODEL REGISTRY</p>
              <h2>Models & capabilities</h2>
            </div>
          </div>
          <div class="model-register-row">
            <input v-model="modelKey" placeholder="Provider model ID" />
            <label class="check-row">
              <input v-model="capabilities.text_generation" type="checkbox" /> Generate
            </label>
            <label class="check-row">
              <input v-model="capabilities.streaming" type="checkbox" /> Stream
            </label>
            <label class="check-row">
              <input v-model="capabilities.embeddings" type="checkbox" /> Embed
            </label>
            <label class="check-row">
              <input v-model="capabilities.tools" type="checkbox" /> Tools
            </label>
            <label class="check-row">
              <input v-model="capabilities.structured_output" type="checkbox" /> Structured
            </label>
            <button type="button" :disabled="!modelKey" @click="addModel">Register model</button>
          </div>

          <div v-for="model in models.selectedProviderModels" :key="model.id" class="model-row">
            <div class="model-editor-main">
              <label>
                Display name
                <input v-model="modelDisplayNames[model.id]" maxlength="200" />
              </label>
              <small>Provider model ID: {{ model.model_key }}</small>
              <small>
                {{
                  [
                    model.capabilities.text_generation ? "gen" : "",
                    model.capabilities.streaming ? "stream" : "",
                    model.capabilities.embeddings ? "embed" : "",
                    model.capabilities.tools ? "tools" : "",
                    model.capabilities.structured_output ? "structured" : "",
                  ]
                    .filter(Boolean)
                    .join(" · ") || "no capabilities"
                }}
              </small>
            </div>
            <div class="model-management-actions">
              <label class="check-row">
                <input v-model="modelEnabled[model.id]" type="checkbox" /> Enabled
              </label>
              <button type="button" class="secondary" @click="saveModel(model)">Save</button>
              <button type="button" class="danger secondary" @click="deleteModel(model)">Remove</button>
            </div>
          </div>
        </section>

        <section class="panel-card">
          <div class="section-heading">
            <div>
              <p class="eyebrow">DEFAULT ROUTING</p>
              <h2>Model bindings</h2>
            </div>
          </div>
          <div class="default-grid">
            <label>
              Generation model
              <select v-model="generationDefault">
                <option :value="null">None</option>
                <option v-for="model in models.generationModels" :key="model.id" :value="model.id">
                  {{ model.display_name || model.model_key }}
                </option>
              </select>
            </label>
            <label>
              Embedding model
              <select v-model="embeddingDefault">
                <option :value="null">None</option>
                <option v-for="model in models.embeddingModels" :key="model.id" :value="model.id">
                  {{ model.display_name || model.model_key }}
                </option>
              </select>
            </label>
            <button type="button" @click="saveDefaults">Save bindings</button>
          </div>
        </section>

        <section class="panel-card">
          <div class="section-heading">
            <div>
              <p class="eyebrow">GATEWAY SMOKE TEST</p>
              <h2>Generation transport</h2>
            </div>
          </div>
          <textarea v-model="testPrompt" rows="4" />
          <div class="actions">
            <button type="button" @click="runGeneration(false)">Generate</button>
            <button type="button" class="secondary" @click="runGeneration(true)">Stream</button>
          </div>
          <pre v-if="models.testOutput" class="model-output"><code>{{ models.testOutput }}</code></pre>
        </section>
      </template>
    </div>
  </section>
</template>

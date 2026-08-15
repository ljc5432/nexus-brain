<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from "vue";

import ServiceCard from "./components/ServiceCard.vue";
import { useRuntimeStore } from "./stores/runtime";

const runtime = useRuntimeStore();

const services = computed(() => {
  if (!runtime.snapshot) return [];
  return [runtime.snapshot.api, runtime.snapshot.qdrant, runtime.snapshot.worker];
});

onMounted(() => runtime.startPolling());
onBeforeUnmount(() => runtime.stopPolling());
</script>

<template>
  <main class="shell">
    <section class="hero">
      <p class="eyebrow">NEXUS-BRAIN 2.0 · S1 DESKTOP RUNTIME</p>
      <h1>One window. Three managed services.</h1>
      <p class="subtitle">
        Tauri now supervises the API, Qdrant and Worker instead of requiring three developer terminals.
      </p>

      <div v-if="!runtime.insideDesktop" class="notice">
        Browser mode only validates the Vue shell. Start the Tauri desktop app to inspect managed runtime services.
      </div>

      <template v-else>
        <div class="runtime-summary">
          <span class="dot" :class="{ ready: runtime.ready }" />
          <div>
            <strong>{{ runtime.ready ? "Desktop runtime ready" : "Desktop runtime starting" }}</strong>
            <p v-if="runtime.snapshot">Data: {{ runtime.snapshot.data_dir }}</p>
          </div>
        </div>

        <div v-if="runtime.snapshot" class="service-grid">
          <ServiceCard v-for="service in services" :key="service.name" :service="service" />
        </div>

        <p v-if="runtime.error" class="error">{{ runtime.error }}</p>
        <p v-if="runtime.snapshot?.last_error" class="error">
          Runtime startup error: {{ runtime.snapshot.last_error }}
        </p>

        <div class="actions">
          <button type="button" :disabled="runtime.loading" @click="runtime.restart">
            {{ runtime.loading ? "Restarting…" : "Restart runtime" }}
          </button>
          <button type="button" class="secondary" @click="runtime.refreshLogs">Refresh logs</button>
        </div>

        <section
          v-if="runtime.snapshot && !runtime.snapshot.first_run_completed"
          class="wizard"
        >
          <p class="eyebrow">FIRST-RUN CHECK</p>
          <h2>Runtime foundation</h2>
          <p>
            S1 verifies local process lifecycle and persistent data paths. Provider configuration is intentionally deferred to S3.
          </p>
          <button
            type="button"
            :disabled="!runtime.ready"
            @click="runtime.completeFirstRun"
          >
            Complete runtime setup
          </button>
        </section>

        <details v-if="runtime.logs.length" class="logs">
          <summary>Runtime logs (latest {{ runtime.logs.length }})</summary>
          <pre><code>{{ runtime.logs.map((item) => `[${item.service}/${item.stream}] ${item.line}`).join("\n") }}</code></pre>
        </details>
      </template>
    </section>
  </main>
</template>

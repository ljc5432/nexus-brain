<script setup lang="ts">
import type { ServiceSnapshot } from "../types/runtime";

defineProps<{ service: ServiceSnapshot }>();
</script>

<template>
  <article class="service-card">
    <div class="service-head">
      <strong>{{ service.name }}</strong>
      <span class="status" :class="`status-${service.status}`">{{ service.status }}</span>
    </div>
    <dl>
      <template v-if="service.pid">
        <dt>PID</dt><dd>{{ service.pid }}</dd>
      </template>
      <template v-if="service.base_url">
        <dt>Endpoint</dt><dd>{{ service.base_url }}</dd>
      </template>
      <template v-if="service.detail">
        <dt>Detail</dt><dd>{{ service.detail }}</dd>
      </template>
    </dl>
  </article>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";

import type {
  DocumentElement,
  DocumentInspector,
  ElementKind,
  QualityWarning,
} from "../types/knowledge";

const props = defineProps<{
  open: boolean;
  loading: boolean;
  inspector: DocumentInspector | null;
  error: string | null;
}>();

const emit = defineEmits<{
  close: [];
}>();

const tabs = ["overview", "structure", "chunks", "quality"] as const;
const activeTab = ref<(typeof tabs)[number]>("overview");

watch(
  () => props.open,
  (open) => {
    if (open) activeTab.value = "overview";
  },
);

const structureGroups = computed(() => {
  if (!props.inspector) return [];
  const groups = new Map<string, DocumentElement[]>();
  for (const element of props.inspector.structure.elements) {
    const key = element.location.page
      ? `Page ${element.location.page}`
      : element.location.sheet
        ? `Sheet · ${element.location.sheet}`
        : "Document";
    const items = groups.get(key) ?? [];
    items.push(element);
    groups.set(key, items);
  }
  return [...groups.entries()].map(([label, elements]) => ({ label, elements }));
});

function elementPreview(element: DocumentElement): string {
  if (element.text?.trim()) return element.text.trim();
  if (element.table) {
    const caption = element.table.caption?.trim();
    const headers = element.table.headers.join(" | ");
    return caption || headers || `${element.table.rows.length} table row(s)`;
  }
  if (element.formula) {
    return (
      element.formula.latex ||
      element.formula.source_text ||
      element.formula.mathml ||
      element.formula.omml ||
      "Formula"
    );
  }
  if (element.image) {
    return element.image.description || element.image.caption || element.image.asset_ref || "Image";
  }
  return element.kind;
}

function elementKindLabel(kind: ElementKind): string {
  return kind.replaceAll("_", " ");
}

function percent(value: number): string {
  return `${Math.round(value * 1000) / 10}%`;
}

function duration(value: number | null): string {
  if (value === null) return "—";
  if (value < 1000) return `${value} ms`;
  return `${Math.round(value / 100) / 10} s`;
}

function warningClass(warning: QualityWarning): string {
  return `quality-warning ${warning.severity}`;
}
</script>

<template>
  <div v-if="open" class="inspector-backdrop" @click.self="emit('close')">
    <section class="inspector-panel" role="dialog" aria-modal="true" aria-label="Document Inspector">
      <header class="inspector-header">
        <div>
          <p class="eyebrow">DOCUMENT INSPECTOR</p>
          <h2>{{ inspector?.overview.title ?? "Loading document…" }}</h2>
          <p v-if="inspector" class="muted">{{ inspector.overview.original_filename }}</p>
        </div>
        <button type="button" class="secondary small" @click="emit('close')">Close</button>
      </header>

      <div v-if="loading" class="inspector-loading">Loading persisted Document IR and quality data…</div>
      <div v-else-if="error" class="error">{{ error }}</div>

      <template v-else-if="inspector">
        <nav class="inspector-tabs" aria-label="Inspector sections">
          <button
            v-for="tab in tabs"
            :key="tab"
            type="button"
            class="secondary small"
            :class="{ active: activeTab === tab }"
            @click="activeTab = tab"
          >
            {{ tab }}
          </button>
        </nav>

        <div v-if="activeTab === 'overview'" class="inspector-content">
          <div class="inspector-metrics">
            <article><span>Status</span><strong>{{ inspector.overview.status }}</strong></article>
            <article><span>Parser</span><strong>{{ inspector.overview.parser_id }}</strong></article>
            <article><span>Chunk strategy</span><strong>{{ inspector.overview.chunk_strategy }}</strong></article>
            <article><span>Planned chunks</span><strong>{{ inspector.overview.chunk_count }}</strong></article>
            <article><span>Indexed chunks</span><strong>{{ inspector.overview.indexed_chunk_count }}</strong></article>
            <article><span>Pages</span><strong>{{ inspector.overview.page_count || "—" }}</strong></article>
            <article><span>Sheets</span><strong>{{ inspector.overview.sheet_count || "—" }}</strong></article>
            <article><span>OCR</span><strong>{{ inspector.overview.ocr_used ? "fallback used" : "not used" }}</strong></article>
            <article><span>Total ingestion</span><strong>{{ duration(inspector.overview.ingestion_duration_ms) }}</strong></article>
            <article><span>Parsing</span><strong>{{ duration(inspector.quality.parsing.parsing_ms) }}</strong></article>
            <article><span>Chunking</span><strong>{{ duration(inspector.quality.chunking.chunking_ms) }}</strong></article>
            <article><span>Embedding</span><strong>{{ inspector.overview.embedding_dimensions ? `${inspector.overview.embedding_dimensions}D` : "—" }}</strong></article>
            <article><span>Quality</span><strong>{{ inspector.quality.status }}</strong></article>
          </div>
          <dl class="inspector-details">
            <dt>Document IR</dt><dd>{{ inspector.overview.document_ir_schema }}</dd>
            <dt>Chunk plan</dt><dd>{{ inspector.overview.chunk_plan_schema }}</dd>
            <dt>Media type</dt><dd>{{ inspector.overview.media_type }}</dd>
            <dt>Embedding model</dt><dd>{{ inspector.overview.embedding_model_id ?? "—" }}</dd>
          </dl>
        </div>

        <div v-else-if="activeTab === 'structure'" class="inspector-content inspector-scroll">
          <div class="structure-summary">
            <span v-for="(count, kind) in inspector.quality.coverage.element_counts" :key="kind">
              <strong>{{ count }}</strong> {{ kind }}
            </span>
          </div>
          <section v-for="group in structureGroups" :key="group.label" class="structure-group">
            <h3>{{ group.label }}</h3>
            <article v-for="element in group.elements" :key="element.id" class="structure-element">
              <div class="structure-element-head">
                <span class="element-kind">{{ elementKindLabel(element.kind) }}</span>
                <small>#{{ element.order }} · {{ element.id }}</small>
              </div>
              <p>{{ elementPreview(element) }}</p>
              <small v-if="element.location.cell_range">Range {{ element.location.cell_range }}</small>
            </article>
          </section>
        </div>

        <div v-else-if="activeTab === 'chunks'" class="inspector-content inspector-scroll">
          <div class="chunk-summary">
            <span>Target {{ inspector.chunk_plan.target_size_chars }} chars</span>
            <span>Overlap {{ inspector.chunk_plan.overlap_chars }} chars</span>
            <span>{{ inspector.chunk_plan.parents.length }} parent section(s)</span>
          </div>
          <article v-for="chunk in inspector.chunk_plan.chunks" :key="chunk.index" class="inspector-chunk">
            <div class="chunk-head">
              <strong>Chunk #{{ chunk.index }}</strong>
              <span>{{ chunk.char_count }} chars</span>
            </div>
            <div class="chunk-provenance">
              <span v-if="chunk.provenance.heading_path.length">{{ chunk.provenance.heading_path.join(" › ") }}</span>
              <span v-if="chunk.provenance.pages.length">Page {{ chunk.provenance.pages.join(", ") }}</span>
              <span v-if="chunk.provenance.sheets.length">Sheet {{ chunk.provenance.sheets.join(", ") }}</span>
              <span>{{ chunk.provenance.parent_key }}</span>
              <span v-if="chunk.provenance.split_element">fallback split</span>
            </div>
            <pre>{{ chunk.text }}</pre>
          </article>
        </div>

        <div v-else class="inspector-content inspector-scroll">
          <div class="quality-status-row">
            <strong :class="`quality-state ${inspector.quality.status}`">{{ inspector.quality.status }}</strong>
            <span>Chunk heuristic {{ inspector.quality.chunking.heuristic_score }}/100</span>
          </div>

          <div class="quality-grid">
            <article><span>Text structure</span><strong>{{ percent(inspector.quality.coverage.text_coverage) }}</strong></article>
            <article><span>Table structure</span><strong>{{ percent(inspector.quality.coverage.table_coverage) }}</strong></article>
            <article><span>Formula structure</span><strong>{{ percent(inspector.quality.coverage.formula_coverage) }}</strong></article>
            <article><span>Image structure</span><strong>{{ percent(inspector.quality.coverage.image_coverage) }}</strong></article>
            <article><span>Source coverage</span><strong>{{ percent(inspector.quality.chunking.source_element_coverage) }}</strong></article>
            <article><span>Heading context</span><strong>{{ percent(inspector.quality.chunking.heading_context_coverage) }}</strong></article>
            <article><span>Duplicate chunks</span><strong>{{ percent(inspector.quality.chunking.duplicate_chunk_ratio) }}</strong></article>
            <article><span>Atomic splits</span><strong>{{ inspector.quality.chunking.atomic_split_count }}</strong></article>
          </div>

          <div v-if="inspector.quality.warnings.length" class="quality-warning-list">
            <article
              v-for="warning in inspector.quality.warnings"
              :key="warning.code"
              :class="warningClass(warning)"
            >
              <strong>{{ warning.code }}</strong>
              <p>{{ warning.message }}</p>
            </article>
          </div>
          <div v-else class="quality-pass-copy">No deterministic ingestion warnings were detected.</div>
        </div>
      </template>
    </section>
  </div>
</template>

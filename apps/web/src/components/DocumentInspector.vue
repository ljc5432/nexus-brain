<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";

import { useKnowledgeStore } from "../stores/knowledge";
import type {
  DocumentElement,
  DocumentInspector,
  ElementKind,
  QualityWarning,
  RetrievalResponse,
} from "../types/knowledge";

const props = defineProps<{
  open: boolean;
  loading: boolean;
  inspector: DocumentInspector | null;
  error: string | null;
  initialTab?: "overview" | "structure" | "chunks" | "quality" | "retrieval";
  focusChunkIndex?: number | null;
  focusPage?: number | null;
  focusElementId?: string | null;
}>();

const emit = defineEmits<{
  close: [];
}>();

const knowledge = useKnowledgeStore();
const retrievalQuery = ref("");
const retrievalLoading = ref(false);
const retrievalError = ref<string | null>(null);
const retrievalResult = ref<RetrievalResponse | null>(null);
const panel = ref<HTMLElement | null>(null);
let opener: HTMLElement | null = null;
watch(() => props.open, async (open) => {
  if (open) {
    opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    await nextTick();
    panel.value?.querySelector<HTMLButtonElement>("button")?.focus();
  } else opener?.focus();
});
function dialogKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") { event.stopPropagation(); emit("close"); return; }
  if (event.key !== "Tab") return;
  const controls = Array.from(panel.value?.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex='0']") ?? []).filter((element) => element.offsetParent !== null);
  const first = controls[0];
  const last = controls.at(-1);
  if (!first || !last) { event.preventDefault(); return; }
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
}

const tabs = ["overview", "structure", "chunks", "quality", "retrieval"] as const;
const activeTab = ref<(typeof tabs)[number]>("overview");

watch(
  () => props.open,
  (open) => {
    if (open) {
      activeTab.value = props.initialTab ?? "overview";
      retrievalQuery.value = "";
      retrievalError.value = null;
      retrievalResult.value = null;
      void scrollToFocusedChunk();
    }
  },
);

watch(
  () => [props.inspector, props.focusChunkIndex, activeTab.value] as const,
  () => {
    if (props.open && activeTab.value === "chunks") void scrollToFocusedChunk();
  },
);

async function scrollToFocusedChunk(): Promise<void> {
  if (props.focusChunkIndex === null || props.focusChunkIndex === undefined) return;
  await nextTick();
  const target = panel.value?.querySelector<HTMLElement>(
    `[data-chunk-index="${props.focusChunkIndex}"]`,
  );
  target?.scrollIntoView({ behavior: "smooth", block: "center" });
}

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

async function runRetrieval(): Promise<void> {
  const query = retrievalQuery.value.trim();
  if (!query || retrievalLoading.value) return;
  retrievalLoading.value = true;
  retrievalError.value = null;
  retrievalResult.value = null;
  try {
    retrievalResult.value = await knowledge.retrieve(query);
  } catch (reason) {
    retrievalError.value = reason instanceof Error ? reason.message : String(reason);
  } finally {
    retrievalLoading.value = false;
  }
}

function score(value: number | null): string {
  if (value === null) return "—";
  return value.toFixed(4);
}
</script>

<template>
  <div v-if="open" class="inspector-backdrop" @click.self="emit('close')">
    <section ref="panel" @keydown="dialogKeydown" class="inspector-panel" role="dialog" aria-modal="true" aria-label="文档详情">
      <header class="inspector-header">
        <div>
          <p class="eyebrow">DOCUMENT INSPECTOR</p>
          <h2>{{ inspector?.overview.title ?? "正在读取文档…" }}</h2>
          <p v-if="inspector" class="muted">{{ inspector.overview.original_filename }}</p>
        </div>
        <button type="button" class="secondary small" @click="emit('close')">关闭</button>
      </header>

      <div v-if="loading" class="inspector-loading">正在读取文档结构与解析质量…</div>
      <div v-else-if="error" class="error">{{ error }}</div>

      <template v-else-if="inspector">
        <nav class="inspector-tabs" aria-label="文档详情分类">
          <button
            v-for="tab in tabs"
            :key="tab"
            type="button"
            class="secondary small"
            :class="{ active: activeTab === tab }"
            @click="activeTab = tab"
          >
            {{ ({ overview: "概览", structure: "文档结构", chunks: "知识片段", quality: "解析质量", retrieval: "检索验证" })[tab] }}
          </button>
        </nav>

        <div v-if="activeTab === 'overview'" class="inspector-content">
          <div class="inspector-metrics">
            <article><span>状态</span><strong>{{ inspector.overview.status }}</strong></article>
            <article><span>解析器</span><strong>{{ inspector.overview.parser_id }}</strong></article>
            <article><span>分块策略</span><strong>{{ inspector.overview.chunk_strategy }}</strong></article>
            <article><span>计划片段</span><strong>{{ inspector.overview.chunk_count }}</strong></article>
            <article><span>索引片段</span><strong>{{ inspector.overview.indexed_chunk_count }}</strong></article>
            <article><span>页数</span><strong>{{ inspector.overview.page_count || "—" }}</strong></article>
            <article><span>Sheets</span><strong>{{ inspector.overview.sheet_count || "—" }}</strong></article>
            <article><span>OCR</span><strong>{{ inspector.overview.ocr_used ? "fallback used" : "not used" }}</strong></article>
            <article><span>Total ingestion</span><strong>{{ duration(inspector.overview.ingestion_duration_ms) }}</strong></article>
            <article><span>Parsing</span><strong>{{ duration(inspector.quality.parsing.parsing_ms) }}</strong></article>
            <article><span>Chunking</span><strong>{{ duration(inspector.quality.chunking.chunking_ms) }}</strong></article>
            <article><span>Embedding</span><strong>{{ inspector.overview.embedding_dimensions ? `${inspector.overview.embedding_dimensions}D` : "—" }}</strong></article>
            <article><span>质量状态</span><strong>{{ inspector.quality.status }}</strong></article>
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
          <article
            v-for="chunk in inspector.chunk_plan.chunks"
            :key="chunk.index"
            class="inspector-chunk"
            :class="{ 'citation-focus': chunk.index === props.focusChunkIndex }"
            :data-chunk-index="chunk.index"
          >
            <div class="chunk-head">
              <strong>片段 #{{ chunk.index }}</strong>
              <span>{{ chunk.char_count }} chars</span>
            </div>
            <div class="chunk-provenance">
              <span v-if="chunk.provenance.heading_path.length">{{ chunk.provenance.heading_path.join(" › ") }}</span>
              <span v-if="chunk.provenance.pages.length">Page {{ chunk.provenance.pages.join(", ") }}</span>
              <span v-if="chunk.provenance.sheets.length">Sheet {{ chunk.provenance.sheets.join(", ") }}</span>
              <span>{{ chunk.provenance.parent_key }}</span>
              <span v-if="chunk.provenance.split_element">fallback split</span>
            </div>
            <div
              v-if="chunk.index === props.focusChunkIndex && (props.focusPage || props.focusElementId)"
              class="citation-target-context"
            >
              <strong>Citation target</strong>
              <span v-if="props.focusPage">page {{ props.focusPage }}</span>
              <span v-if="props.focusElementId">element {{ props.focusElementId }}</span>
            </div>
            <pre>{{ chunk.text }}</pre>
          </article>
        </div>

        <div v-else-if="activeTab === 'quality'" class="inspector-content inspector-scroll">
          <div class="quality-status-row">
            <strong :class="`quality-state ${inspector.quality.status}`">{{ inspector.quality.status }}</strong>
            <span>Chunk heuristic {{ inspector.quality.chunking.heuristic_score }}/100</span>
          </div>

          <div class="quality-grid">
            <article><span>Text structure</span><strong>{{ percent(inspector.quality.coverage.text_coverage) }}</strong></article>
            <article><span>表格结构</span><strong>{{ percent(inspector.quality.coverage.table_coverage) }}</strong></article>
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

        <div v-else class="inspector-content inspector-scroll">
          <form class="retrieval-form" @submit.prevent="runRetrieval">
            <div>
              <strong>Hybrid retrieval probe</strong>
              <p class="muted">Dense Qdrant + SQLite FTS5 → RRF → reranker → context assembly.</p>
            </div>
            <div class="retrieval-query-row">
              <input
                v-model="retrievalQuery"
                type="search"
                placeholder="输入问题，检查召回的证据"
                autocomplete="off"
              />
              <button type="submit" :disabled="retrievalLoading || !retrievalQuery.trim()">
                {{ retrievalLoading ? "正在检索…" : "检索" }}
              </button>
            </div>
          </form>

          <div v-if="retrievalError" class="error">{{ retrievalError }}</div>

          <template v-if="retrievalResult">
            <div class="retrieval-trace">
              <span>{{ retrievalResult.trace.strategy_id }}</span>
              <span>Reranker {{ retrievalResult.trace.reranker_id }}</span>
              <span>Dense {{ retrievalResult.trace.dense_candidates }}</span>
              <span>FTS5 {{ retrievalResult.trace.lexical_candidates }}</span>
              <span>Fused {{ retrievalResult.trace.fused_candidates }}</span>
              <span>Total {{ retrievalResult.trace.total_ms }} ms</span>
            </div>
            <div v-if="retrievalResult.trace.warnings.length" class="quality-warning-list">
              <article v-for="warning in retrievalResult.trace.warnings" :key="warning" class="quality-warning warning">
                <strong>RETRIEVAL_WARNING</strong>
                <p>{{ warning }}</p>
              </article>
            </div>

            <section class="retrieval-results">
              <h3>召回片段</h3>
              <article v-for="hit in retrievalResult.hits" :key="hit.chunk_id" class="retrieval-hit">
                <div class="chunk-head">
                  <strong>#{{ hit.final_rank }} · Chunk {{ hit.chunk_index }}</strong>
                  <span>RRF {{ score(hit.fusion_score) }}</span>
                </div>
                <div class="chunk-provenance">
                  <span v-if="hit.heading_path.length">{{ hit.heading_path.join(" › ") }}</span>
                  <span v-if="hit.pages.length">Page {{ hit.pages.join(", ") }}</span>
                  <span v-if="hit.sheets.length">Sheet {{ hit.sheets.join(", ") }}</span>
                  <span>Dense {{ score(hit.dense_score) }} · rank {{ hit.dense_rank ?? "—" }}</span>
                  <span>FTS5 {{ score(hit.lexical_score) }} · rank {{ hit.lexical_rank ?? "—" }}</span>
                </div>
                <pre>{{ hit.text }}</pre>
              </article>
              <div v-if="!retrievalResult.hits.length" class="empty-state">未找到匹配的文档依据。</div>
            </section>

            <section class="retrieval-results">
              <h3>拼接后的上下文</h3>
              <p class="muted">{{ retrievalResult.context.total_chars }} chars<span v-if="retrievalResult.context.truncated"> · truncated by budget</span></p>
              <article v-for="passage in retrievalResult.context.passages" :key="passage.primary_chunk_id" class="retrieval-hit">
                <div class="chunk-provenance">
                  <span>{{ passage.chunk_ids.length }} chunk(s)</span>
                  <span v-if="passage.heading_path.length">{{ passage.heading_path.join(" › ") }}</span>
                  <span v-if="passage.pages.length">Page {{ passage.pages.join(", ") }}</span>
                </div>
                <pre>{{ passage.text }}</pre>
              </article>
            </section>
          </template>
        </div>
      </template>
    </section>
  </div>
</template>

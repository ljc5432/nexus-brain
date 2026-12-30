<script setup lang="ts">
import { computed, ref } from "vue";

import { useAssistantStore } from "../stores/assistant";
import { useKnowledgeStore } from "../stores/knowledge";
import { useModelStore } from "../stores/models";
import { useResearchStore } from "../stores/research";
import type { DocumentInspector as DocumentInspectorData } from "../types/knowledge";
import type {
  ResearchAssessment,
  ResearchBudgetSummary,
  ResearchCitationSource,
  ResearchCitationValidation,
  ResearchEvidenceLink,
  ResearchRetrievalTrace,
  ResearchScope,
  ResearchStep,
  ResearchStepMetadata,
  ResearchSubQuestion,
} from "../types/research";
import DocumentInspector from "./DocumentInspector.vue";

const props = defineProps<{
  workspaceName: string | null;
  hasWorkspace: boolean;
}>();

const emit = defineEmits<{
  openDiagnostics: [runId: string];
}>();

const research = useResearchStore();
const assistant = useAssistantStore();
const knowledge = useKnowledgeStore();
const models = useModelStore();
const draft = ref("");
const sourceInspector = ref<DocumentInspectorData | null>(null);
const sourceLoading = ref(false);
const sourceError = ref<string | null>(null);
const sourceOpen = ref(false);
const sourceChunkIndex = ref<number | null>(null);
const sourcePage = ref<number | null>(null);
const sourceElementId = ref<string | null>(null);

const defaultResearchModel = computed(() => {
  const id = models.settings.default_generation_model_id;
  if (!id) return null;
  return (
    models.generationModels.find(
      (model) => model.id === id && model.capabilities.structured_output,
    ) ?? null
  );
});

const canCreate = computed(
  () =>
    props.hasWorkspace &&
    Boolean(defaultResearchModel.value) &&
    !research.creating &&
    draft.value.trim().length >= 2,
);

const scope = computed(() => parseJson<ResearchScope>(research.detail?.run.scope_json ?? null));
const assessment = computed(() => parseJson<ResearchAssessment>(research.detail?.run.assessment_json ?? null));
const budget = computed(() => parseJson<ResearchBudgetSummary>(research.detail?.run.budget_state_json ?? null));
const outcomeLabels: Record<string, string> = {
  pending: "待验收", sufficient: "已形成成果", partial: "部分完成", insufficient: "证据不足",
  conflicted: "存在冲突", not_assessed: "待检查", automated_checked: "已自动检查",
  automated_reviewed: "已自动检查", supported: "自动检查通过", needs_review: "需要复核",
  automated_review_passed: "自动检查通过", insufficient_evidence: "证据不足",
};
function outcomeLabel(value?: string): string { return value ? outcomeLabels[value] ?? value : "待验收"; }
function criterionText(id: string): string {
  const index = Number(id.replace(/^C/, "")) - 1;
  return scope.value?.success_criteria[index] ?? id;
}
function taskCriteria(question: ResearchSubQuestion): string[] {
  return parseJson<string[]>(question.criterion_ids_json ?? null) ?? [];
}
function exportReport(): void {
  const report = research.detail?.report;
  if (!report?.report_markdown) return;
  const blob = new Blob([report.report_markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `research-${research.activeRun?.id ?? "report"}.md`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const citationValidation = computed(() =>
  parseJson<ResearchCitationValidation>(
    research.detail?.report?.citation_validation_json ?? null,
  ),
);
const citationByLabel = computed(() => {
  const result = new Map<string, ResearchCitationSource>();
  for (const source of citationValidation.value?.sources ?? []) result.set(source.label, source);
  return result;
});
const evidenceById = computed(
  () => new Map((research.detail?.evidence ?? []).map((item) => [item.id, item])),
);
const fallbackSteps = computed(() =>
  (research.detail?.steps ?? []).filter((step) => stepMetadata(step)?.fallback === true),
);
type ReportBlockKind = "h1" | "h2" | "h3" | "bullet" | "paragraph";

interface ReportBlock {
  key: number;
  kind: ReportBlockKind;
  text: string;
}

const reportBlocks = computed<ReportBlock[]>(() => {
  const markdown = research.detail?.report?.report_markdown ?? "";
  const blocks: ReportBlock[] = [];
  markdown.split("\n").forEach((line, index) => {
    const text = line.trim();
    if (!text) return;
    if (text.startsWith("### ")) {
      blocks.push({ key: index, kind: "h3", text: text.slice(4) });
      return;
    }
    if (text.startsWith("## ")) {
      blocks.push({ key: index, kind: "h2", text: text.slice(3) });
      return;
    }
    if (text.startsWith("# ")) {
      blocks.push({ key: index, kind: "h1", text: text.slice(2) });
      return;
    }
    if (text.startsWith("- ")) {
      blocks.push({ key: index, kind: "bullet", text: text.slice(2) });
      return;
    }
    blocks.push({ key: index, kind: "paragraph", text });
  });
  return blocks;
});

function parseJson<T>(value: string | null): T | null {
  if (!value) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    if (parsed && typeof parsed === "object") return parsed as T;
  } catch {
    return null;
  }
  return null;
}

function stepMetadata(step: ResearchStep): ResearchStepMetadata | null {
  return parseJson<ResearchStepMetadata>(step.metadata_json);
}

function retrievalTrace(question: ResearchSubQuestion): ResearchRetrievalTrace | null {
  return parseJson<ResearchRetrievalTrace>(question.retrieval_trace_json);
}

function linksForQuestion(questionId: string): ResearchEvidenceLink[] {
  return (research.detail?.evidence_links ?? [])
    .filter((item) => item.sub_question_id === questionId)
    .sort((left, right) => (left.final_rank ?? 999) - (right.final_rank ?? 999));
}

function evidenceUsageCount(evidenceId: string): number {
  return (research.detail?.evidence_links ?? []).filter((link) => link.evidence_id === evidenceId)
    .length;
}

function formatDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function formatElapsed(): string {
  const run = research.activeRun;
  if (!run?.started_at) return "not started";
  const started = new Date(run.started_at).getTime();
  const ended = run.completed_at ? new Date(run.completed_at).getTime() : Date.now();
  if (!Number.isFinite(started) || !Number.isFinite(ended)) return "—";
  const seconds = Math.max(0, Math.round((ended - started) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return `${minutes}m ${remainder}s`;
}

function score(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : value.toFixed(4);
}

async function createRun(): Promise<void> {
  const query = draft.value.trim();
  if (!query || !canCreate.value || !defaultResearchModel.value) return;
  try {
    let conversationId = assistant.activeConversationId;
    if (!conversationId) {
      const conversation = await assistant.createConversation();
      conversationId = conversation.id;
    }
    await research.create(query, conversationId, defaultResearchModel.value.id);
    draft.value = "";
  } catch {
    // Research/Assistant stores retain the user-facing error.
  }
}

async function control(action: "pause" | "resume" | "cancel"): Promise<void> {
  try {
    await research.control(action);
  } catch {
    // The store keeps the durable backend error visible.
  }
}

async function openSource(target: {
  document_id: string;
  chunk_index: number;
  page: number | null;
  element_id: string | null;
}): Promise<void> {
  sourceOpen.value = true;
  sourceLoading.value = true;
  sourceError.value = null;
  sourceInspector.value = null;
  sourceChunkIndex.value = target.chunk_index;
  sourcePage.value = target.page;
  sourceElementId.value = target.element_id;
  try {
    sourceInspector.value = await knowledge.inspect(target.document_id);
  } catch (reason) {
    sourceError.value = reason instanceof Error ? reason.message : String(reason);
  } finally {
    sourceLoading.value = false;
  }
}

function openEvidenceById(evidenceId: string): void {
  const item = evidenceById.value.get(evidenceId);
  if (item) void openSource(item);
}

function inlineParts(text: string): Array<{ key: string; text: string; label: string | null }> {
  const parts: Array<{ key: string; text: string; label: string | null }> = [];
  const pattern = /\[(S\d+)\]/g;
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      parts.push({ key: `text-${last}`, text: text.slice(last, match.index), label: null });
    }
    parts.push({ key: `cite-${match.index}`, text: `[${match[1]}]`, label: match[1] });
    last = pattern.lastIndex;
  }
  if (last < text.length) parts.push({ key: `text-${last}`, text: text.slice(last), label: null });
  return parts;
}

function openCitation(label: string): void {
  const source = citationByLabel.value.get(label);
  if (source) void openSource(source);
}
</script>

<template>
  <section class="research-shell">
    <aside class="research-sidebar">
      <div class="research-sidebar-head">
        <div>
          <p class="eyebrow">深度研究</p>
          <strong>{{ workspaceName ?? "No workspace" }}</strong>
        </div>
        <button type="button" class="secondary small" :disabled="research.loading" @click="research.refresh">
          刷新
        </button>
      </div>

      <div class="research-run-list">
        <p v-if="research.loading" class="muted">正在加载研究记录…</p>
        <p v-else-if="research.runs.length === 0" class="empty-copy">
          围绕工作区资料，开始一次可追踪的多步骤研究。
        </p>
        <button
          v-for="run in research.runs"
          :key="run.id"
          type="button"
          class="research-run-row"
          :class="{ active: run.id === research.activeRunId }"
          @click="research.selectRun(run.id)"
        >
          <span class="research-run-row-head">
            <b class="research-status" :class="run.status">{{ run.status }}</b>
            <small>{{ formatDate(run.updated_at) }}</small>
          </span>
          <strong>{{ run.query }}</strong>
          <small>{{ run.current_step ?? "queued" }}</small>
        </button>
      </div>
    </aside>

    <div class="research-main">
      <header class="research-main-head">
        <div>
          <p class="eyebrow">RESEARCH MODE</p>
          <h2>从问题出发，让研究结论关联到证据</h2>
          <p class="muted">围绕工作区证据展开研究，保留执行步骤与报告依据。</p>
        </div>
      </header>

      <form class="research-composer" @submit.prevent="createRun">
        <textarea
          v-model="draft"
          rows="3"
          :disabled="!hasWorkspace || research.creating"
          placeholder="提出一个需要多步骤研究的问题…"
        />
        <div class="research-composer-foot">
          <span v-if="!hasWorkspace" class="muted">请先选择工作区。</span>
          <span v-else-if="!defaultResearchModel" class="research-warning">
            默认生成模型需要支持结构化输出。
          </span>
          <span v-else class="muted">
            Model · {{ defaultResearchModel.display_name ?? defaultResearchModel.model_key }}
          </span>
          <button type="submit" :disabled="!canCreate">
            {{ research.creating ? "正在创建…" : "开始研究" }}
          </button>
        </div>
      </form>

      <p v-if="research.error" class="error research-error">{{ research.error }}</p>

      <div v-if="!research.activeRun" class="research-empty">
        尚未选择研究记录。
      </div>

      <div v-else class="research-detail">
        <section class="research-status-card" :class="research.activeRun.status">
          <div>
            <div class="research-status-title">
              <span class="research-status" :class="research.activeRun.status">{{ research.activeRun.status }}</span>
              <strong>{{ research.activeRun.query }}</strong>
            </div>
            <p>
              Step <code>{{ research.activeRun.current_step ?? "queued" }}</code>
              · elapsed {{ formatElapsed() }}
              · updated {{ formatDate(research.activeRun.updated_at) }}
            </p>
            <p v-if="research.activeRun.error_code" class="research-failure-copy">
              {{ research.activeRun.error_code }}
            </p>
            <p v-if="research.activeRun.contract_version === 2" class="muted">
              成果：{{ outcomeLabel(research.activeRun.quality_status) }}
              · 证据版本 {{ research.activeRun.evidence_revision ?? 0 }}
              · 检索 {{ research.activeRun.retrieval_query_count ?? 0 }}/16
              · 补查 {{ research.activeRun.supplemental_query_count ?? 0 }}/2
            </p>
            <p v-if="budget" class="muted">
              模型请求 {{ budget.request_count ?? 0 }}/{{ budget.limits?.max_requests ?? 24 }}
              · 输入 {{ budget.input_tokens ?? 0 }} / 输出 {{ budget.output_tokens ?? 0 }} tokens
              · {{ budget.monetary_cost_known ? `估算费用 ¥${((budget.cost_micros ?? 0) / 1000000).toFixed(4)}` : "费用未定价" }}
              <span v-if="budget.unknown_requests" class="research-warning"> · {{ budget.unknown_requests }} 次请求用量待确认</span>
            </p>
            <p v-if="research.activeRun.stop_reason" class="research-warning">停止原因：{{ research.activeRun.stop_reason }}</p>
            <p v-if="research.activeRun.pause_requested && research.activeRun.status !== 'paused'" class="research-warning">
              Pause requested. The worker will stop at the next durable safe boundary.
            </p>
            <p v-if="research.activeRun.cancel_requested && research.activeRun.status !== 'cancelled'" class="research-warning">
              Cancel requested. Unfinished work will stop at the next safe boundary.
            </p>
          </div>
          <div class="research-controls">
            <button
              v-if="research.activeRun.status === 'paused'"
              type="button"
              :disabled="research.controlling"
              @click="control('resume')"
            >
              Resume
            </button>
            <button
              v-else-if="research.activeRun.status === 'pending' || research.activeRun.status === 'running'"
              type="button"
              class="secondary"
              :disabled="research.controlling || research.activeRun.pause_requested || research.activeRun.cancel_requested"
              @click="control('pause')"
            >
              {{ research.activeRun.pause_requested ? "Pause requested" : "Pause" }}
            </button>
            <button
              v-if="['pending', 'running', 'paused'].includes(research.activeRun.status)"
              type="button"
              class="danger"
              :disabled="research.controlling || research.activeRun.cancel_requested"
              @click="control('cancel')"
            >
              {{ research.activeRun.cancel_requested ? "Cancel requested" : "Cancel" }}
            </button>
            <button type="button" class="secondary" @click="emit('openDiagnostics', research.activeRun.id)">
              Open Diagnostics
            </button>
          </div>
        </section>

        <section v-if="fallbackSteps.length" class="research-degraded-card">
          <strong>Deterministic fallback used</strong>
          <span v-for="step in fallbackSteps" :key="step.id">
            {{ step.step_key }} · {{ stepMetadata(step)?.reason ?? "structured output fallback" }}
          </span>
        </section>

        <section v-if="assessment?.criteria?.length" class="research-section">
          <div class="research-section-head"><div><p class="eyebrow">DELIVERABLES</p><h3>研究成果验收</h3></div><span>自动检查 · 仍需核对原文</span></div>
          <div class="research-subquestions">
            <article v-for="item in assessment.criteria" :key="item.criterion_id" class="research-subquestion-card">
              <div class="research-card-head"><strong>{{ item.criterion_id }} · {{ criterionText(item.criterion_id) }}</strong><b>{{ outcomeLabel(item.status) }}</b></div>
              <p>{{ item.reason }}</p>
            </article>
          </div>
        </section>

        <section class="research-section">
          <div class="research-section-head">
            <div>
              <p class="eyebrow">SCOPE</p>
              <h3>研究范围</h3>
            </div>
            <span>{{ research.activeRun.planning_completed_at ? "planning ready" : "pending" }}</span>
          </div>
          <template v-if="scope">
            <p class="research-scope-goal">{{ scope.goal }}</p>
            <div class="research-scope-grid">
              <div>
                <strong>Constraints</strong>
                <ul><li v-for="item in scope.constraints" :key="item">{{ item }}</li></ul>
              </div>
              <div>
                <strong>Success criteria</strong>
                <ul><li v-for="item in scope.success_criteria" :key="item">{{ item }}</li></ul>
              </div>
            </div>
          </template>
          <p v-else class="muted">Scope has not been persisted yet.</p>
        </section>

        <section class="research-section">
          <div class="research-section-head">
            <div>
              <p class="eyebrow">DECOMPOSITION + RETRIEVAL</p>
              <h3>研究子问题</h3>
            </div>
            <span>{{ research.detail?.sub_questions.length ?? 0 }} tasks</span>
          </div>
          <div v-if="research.detail?.sub_questions.length" class="research-subquestions">
            <article v-for="question in research.detail.sub_questions" :key="question.id" class="research-subquestion-card">
              <div class="research-card-head">
                <span>#{{ question.ordinal }}</span>
                <b class="research-status" :class="question.status">{{ question.status }}</b>
              </div>
              <h4>{{ question.question }}</h4>
              <p v-if="question.purpose" class="muted">{{ question.purpose }}</p>
              <p v-if="research.activeRun.contract_version === 2" class="muted">
                成果：{{ outcomeLabel(question.outcome_status) }}
                <span v-if="taskCriteria(question).length"> · 对应目标 {{ taskCriteria(question).join("、") }}</span>
              </p>
              <div class="research-query-box">
                <small>retrieval_query</small>
                <code>{{ question.retrieval_query ?? question.question }}</code>
              </div>
              <div v-if="retrievalTrace(question)" class="research-trace-strip">
                <span>Top-K {{ retrievalTrace(question)?.top_k ?? "—" }}</span>
                <span>Dense {{ retrievalTrace(question)?.trace?.dense_candidates ?? "—" }}</span>
                <span>FTS5 {{ retrievalTrace(question)?.trace?.lexical_candidates ?? "—" }}</span>
                <span>Fused {{ retrievalTrace(question)?.trace?.fused_candidates ?? "—" }}</span>
                <span>{{ retrievalTrace(question)?.trace?.total_ms ?? "—" }} ms</span>
                <span v-if="retrievalTrace(question)?.trace?.dense_error_code" class="research-warning">
                  {{ retrievalTrace(question)?.trace?.dense_error_code }}
                </span>
              </div>
              <div v-if="linksForQuestion(question.id).length" class="research-evidence-mini-list">
                <button
                  v-for="link in linksForQuestion(question.id)"
                  :key="link.id"
                  type="button"
                  class="research-source-chip"
                  @click="openEvidenceById(link.evidence_id)"
                >
                  #{{ link.final_rank ?? "—" }}
                  {{ evidenceById.get(link.evidence_id)?.document_title_snapshot ?? link.evidence_id }}
                  · chunk {{ evidenceById.get(link.evidence_id)?.chunk_index ?? "—" }}
                  · RRF {{ score(link.fusion_score) }}
                  · Dense {{ score(link.dense_score) }}
                  · FTS5 {{ score(link.lexical_score) }}
                </button>
              </div>
              <details v-if="retrievalTrace(question)" class="research-trace-details">
                <summary>Retrieval trace detail</summary>
                <div>
                  <span>strategy {{ retrievalTrace(question)?.trace?.strategy_id ?? "—" }}</span>
                  <span>reranker {{ retrievalTrace(question)?.trace?.reranker_id ?? "—" }}</span>
                  <span>hits {{ retrievalTrace(question)?.hit_ids?.length ?? 0 }}</span>
                  <span>canonical evidence {{ retrievalTrace(question)?.evidence_ids?.length ?? 0 }}</span>
                </div>
                <code v-if="retrievalTrace(question)?.hit_ids?.length">
                  hit_ids: {{ retrievalTrace(question)?.hit_ids?.join(", ") }}
                </code>
                <code v-if="retrievalTrace(question)?.evidence_ids?.length">
                  evidence_ids: {{ retrievalTrace(question)?.evidence_ids?.join(", ") }}
                </code>
                <p v-for="warning in retrievalTrace(question)?.trace?.warnings ?? []" :key="warning" class="research-warning">
                  {{ warning }}
                </p>
              </details>
            </article>
          </div>
          <p v-else class="muted">研究子问题 will appear after decomposition.</p>
        </section>

        <section class="research-section">
          <div class="research-section-head">
            <div>
              <p class="eyebrow">CANONICAL EVIDENCE</p>
              <h3>证据清单</h3>
            </div>
            <span>{{ research.detail?.evidence.length ?? 0 }} canonical items</span>
          </div>
          <div v-if="research.detail?.evidence.length" class="research-evidence-grid">
            <article v-for="item in research.detail.evidence" :key="item.id" class="research-evidence-card">
              <div class="research-card-head">
                <strong>{{ item.document_title_snapshot }}</strong>
                <span>{{ evidenceUsageCount(item.id) }} SQ link(s)</span>
              </div>
              <div class="research-provenance">
                <span>chunk {{ item.chunk_index }}</span>
                <span v-if="item.page">page {{ item.page }}</span>
                <span v-if="item.element_id">element {{ item.element_id }}</span>
              </div>
              <p>{{ item.excerpt }}</p>
              <button type="button" class="secondary small" @click="openSource(item)">Open source</button>
            </article>
          </div>
          <p v-else class="muted">Canonical evidence will appear after sub-question retrieval.</p>
        </section>

        <section class="research-section">
          <div class="research-section-head">
            <div>
              <p class="eyebrow">CLAIM LEDGER</p>
              <h3>结论与证据关系</h3>
            </div>
            <span>{{ research.detail?.claims.length ?? 0 }} claims</span>
          </div>
          <div v-if="research.detail?.claims.length" class="research-claims">
            <article v-for="claim in research.detail.claims" :key="claim.id" class="research-claim-card">
              <div class="research-card-head">
                <span>Claim {{ claim.ordinal }}</span>
                <b class="research-claim-class" :class="claim.classification">
                  {{ claim.classification.replaceAll('_', ' ') }}
                </b>
              </div>
              <p>{{ claim.claim }}</p>
              <div v-if="claim.evidence.length" class="research-evidence-mini-list">
                <button
                  v-for="relation in claim.evidence"
                  :key="`${relation.relation}-${relation.evidence_id}`"
                  type="button"
                  class="research-source-chip"
                  :class="relation.relation"
                  @click="openEvidenceById(relation.evidence_id)"
                >
                  {{ relation.relation }} · {{ evidenceById.get(relation.evidence_id)?.document_title_snapshot ?? relation.evidence_id }}
                </button>
              </div>
            </article>
          </div>
          <p v-else class="muted">Claims will appear after the 证据清单 step.</p>
        </section>

        <section class="research-section research-report-section">
          <div class="research-section-head">
            <div>
              <p class="eyebrow">FINAL REPORT</p>
              <h3>研究报告</h3>
            </div>
            <button v-if="research.detail?.report?.report_markdown" type="button" class="secondary small" @click="exportReport">导出 Markdown</button>
            <span
              v-if="citationValidation"
              class="research-validation"
              :class="citationValidation.status"
            >
              来源与结构检查：{{ citationValidation.status }} · {{ citationValidation.source_count }} 个来源
            </span>
            <span v-else>not ready</span>
          </div>

          <div v-if="reportBlocks.length" class="research-report">
            <template v-for="block in reportBlocks" :key="block.key">
              <h2 v-if="block.kind === 'h1'">{{ block.text }}</h2>
              <h3 v-else-if="block.kind === 'h2'">{{ block.text }}</h3>
              <h4 v-else-if="block.kind === 'h3'">{{ block.text }}</h4>
              <p v-else :class="{ 'research-report-bullet': block.kind === 'bullet' }">
                <span v-if="block.kind === 'bullet'">• </span>
                <template v-for="part in inlineParts(block.text)" :key="part.key">
                  <button
                    v-if="part.label"
                    type="button"
                    class="research-inline-citation"
                    :disabled="!citationByLabel.has(part.label)"
                    @click="openCitation(part.label)"
                  >
                    {{ part.text }}
                  </button>
                  <span v-else>{{ part.text }}</span>
                </template>
              </p>
            </template>
          </div>
          <p v-else class="muted">
            The final report appears after synthesis and deterministic citation validation.
          </p>
        </section>

        <details class="research-section research-step-details">
          <summary>Durable step attempts</summary>
          <div class="research-step-list">
            <article v-for="step in research.detail?.steps ?? []" :key="step.id">
              <div>
                <strong>{{ step.step_key }}</strong>
                <small>attempt {{ step.attempt_no }}</small>
              </div>
              <span class="research-status" :class="step.status">{{ step.status }}</span>
              <code v-if="step.error_code">{{ step.error_code }}</code>
            </article>
          </div>
        </details>
      </div>
    </div>

    <DocumentInspector
      :open="sourceOpen"
      :loading="sourceLoading"
      :inspector="sourceInspector"
      :error="sourceError"
      initial-tab="chunks"
      :focus-chunk-index="sourceChunkIndex"
      :focus-page="sourcePage"
      :focus-element-id="sourceElementId"
      @close="sourceOpen = false"
    />
  </section>
</template>

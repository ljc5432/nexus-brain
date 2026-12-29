<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";

import AppIcon from "./AppIcon.vue";
import type { Citation } from "../types/assistant";
import type { DocumentInspector as DocumentInspectorData } from "../types/knowledge";
import { useAssistantStore } from "../stores/assistant";
import { useKnowledgeStore } from "../stores/knowledge";
import DocumentInspector from "./DocumentInspector.vue";

const props = defineProps<{
  workspaceName: string | null;
  hasWorkspace: boolean;
  hasGenerationModel: boolean;
}>();

const assistant = useAssistantStore();
const knowledge = useKnowledgeStore();
const draft = ref("");
const sourceInspector = ref<DocumentInspectorData | null>(null);
const sourceLoading = ref(false);
const sourceError = ref<string | null>(null);
const sourceOpen = ref(false);
const sourceChunkIndex = ref<number | null>(null);
const messagesEnd = ref<HTMLElement | null>(null);

const canSend = computed(
  () =>
    props.hasWorkspace &&
    props.hasGenerationModel &&
    !assistant.streaming &&
    draft.value.trim().length > 0,
);

watch(
  () => assistant.messages.length,
  () => void scrollToEnd(),
);

watch(
  () => assistant.messages.at(-1)?.content,
  () => void scrollToEnd(),
);

async function scrollToEnd(): Promise<void> {
  await nextTick();
  messagesEnd.value?.scrollIntoView({ behavior: "smooth", block: "end" });
}

async function send(): Promise<void> {
  const query = draft.value.trim();
  if (!query || !canSend.value) return;
  draft.value = "";
  await assistant.send(query);
}

function keydown(event: KeyboardEvent): void {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    void send();
  }
}

async function openCitation(citation: Citation): Promise<void> {
  sourceOpen.value = true;
  sourceLoading.value = true;
  sourceError.value = null;
  sourceInspector.value = null;
  sourceChunkIndex.value = citation.chunk_index;
  try {
    sourceInspector.value = await knowledge.inspect(citation.document_id);
  } catch (reason) {
    sourceError.value = reason instanceof Error ? reason.message : String(reason);
  } finally {
    sourceLoading.value = false;
  }
}
</script>

<template>
  <section class="assistant-shell">
    <aside class="assistant-sidebar">
      <div class="assistant-sidebar-head">
        <div>
          <p class="eyebrow">最近会话</p>
          <strong>{{ workspaceName ?? "未选择工作区" }}</strong>
        </div>
        <button
          type="button"
          class="small"
          :disabled="!hasWorkspace || assistant.streaming"
          @click="assistant.createConversation()"
        >
          新建
        </button>
      </div>

      <div class="assistant-conversations">
        <p v-if="assistant.loading" class="muted">正在加载会话…</p>
        <p v-else-if="assistant.conversations.length === 0" class="empty-copy">
          从一个问题开始，让答案连接到你的资料。
        </p>
        <article
          v-for="conversation in assistant.conversations"
          :key="conversation.id"
          class="assistant-conversation-row"
          :class="{ active: conversation.id === assistant.activeConversationId }"
        >
          <button
            type="button"
            class="assistant-conversation-select"
            :disabled="assistant.streaming"
            @click="assistant.selectConversation(conversation.id)"
          >
            <span>{{ conversation.title }}</span>
            <small>{{ new Date(conversation.updated_at).toLocaleString() }}</small>
          </button>
          <button
            type="button"
            class="secondary small assistant-conversation-delete"
            :disabled="assistant.streaming"
            aria-label="归档会话"
            title="归档会话"
            @click="assistant.archiveConversation(conversation.id)"
          >
            ×
          </button>
        </article>
      </div>
    </aside>

    <div class="assistant-main">
      <header class="assistant-main-head">
        <div>
          <h2>{{ assistant.activeConversation?.title ?? "新的问答" }}</h2>
          <p class="muted">
            检索项目资料，回答附带可回看的来源。
          </p>
        </div>

        <button class="secondary small compact-new-chat" type="button" :disabled="!hasWorkspace || assistant.streaming" @click="assistant.createConversation()">新建会话</button>
        <div class="assistant-mode" role="group" aria-label="问答知识模式">
          <button
            type="button"
            class="secondary small"
            :class="{ active: assistant.mode === 'knowledge_only' }"
            :disabled="assistant.streaming"
            @click="assistant.mode = 'knowledge_only'"
          >
            仅知识库
          </button>
          <button
            type="button"
            class="secondary small"
            :class="{ active: assistant.mode === 'knowledge_plus_model' }"
            :disabled="assistant.streaming"
            @click="assistant.mode = 'knowledge_plus_model'"
          >
            知识库 + 模型
          </button>
        </div>
      </header>

      <div v-if="!hasWorkspace" class="assistant-empty">
        请先选择或创建一个工作区。
      </div>
      <div v-else-if="!hasGenerationModel" class="assistant-empty">
        请在模型设置中配置默认生成模型，再开始问答。
      </div>

      <div v-else class="assistant-messages">
        <div v-if="assistant.messages.length === 0" class="assistant-welcome">
          <span class="assistant-welcome-mark"><AppIcon name="model" :size="27" /></span>
          <p class="eyebrow">ASK WITH CONTEXT</p>
          <h3>让每个问题，都有据可循。</h3>
          <p>
            仅知识库模式基于资料回答；知识库 + 模型模式会区分文档依据与模型补充。
          </p>
          <div class="prompt-suggestions"><button v-for="prompt in ['这个项目的目标和范围是什么？', '文档提到了哪些技术方案？', '有哪些需要进一步确认的事项？']" :key="prompt" type="button" @click="draft = prompt">{{ prompt }}<AppIcon name="arrow" :size="14" /></button></div>
        </div>

        <article
          v-for="message in assistant.messages"
          :key="message.id"
          class="assistant-message"
          :class="message.role"
        >
          <div class="assistant-message-meta">
            <strong>{{ message.role === "user" ? "你" : "Nexus Brain" }}</strong>
            <span v-if="message.role === 'assistant'">{{ message.mode === "knowledge_only" ? "仅知识库" : "知识库 + 模型" }}</span>
            <span v-if="message.status === 'pending'">正在生成…</span>
            <span v-else-if="message.status === 'failed'" class="assistant-failed">
              {{ message.error_code ?? "failed" }}
            </span>
          </div>
          <p class="assistant-message-content">
            {{ message.content || (message.status === "pending" ? "…" : "") }}
          </p>

          <div v-if="message.citations.length" class="assistant-citations">
            <button
              v-for="citation in message.citations"
              :key="citation.id"
              type="button"
              class="assistant-citation"
              @click="openCitation(citation)"
            >
              [{{ citation.label }}]
              {{ citation.document_title }}
              <span v-if="citation.page">· p.{{ citation.page }}</span>
              <span>· 片段 {{ citation.chunk_index }}</span>
            </button>
          </div>
        </article>
        <div ref="messagesEnd" />
      </div>

      <div v-if="assistant.retrieval" class="assistant-retrieval-strip">
        <span :class="{ weak: !assistant.retrieval.has_workspace_evidence }">
          {{
            assistant.retrieval.has_workspace_evidence
              ? "已找到工作区依据"
              : "未找到可靠的工作区依据"
          }}
        </span>
        <span>向量 {{ assistant.retrieval.dense_candidates }}</span>
        <span>FTS5 {{ assistant.retrieval.lexical_candidates }}</span>
        <span>融合 {{ assistant.retrieval.fused_candidates }}</span>
        <span>{{ assistant.retrieval.total_ms }} ms</span>
        <span v-if="assistant.retrieval.query_understanding.used_history">已结合上下文改写</span>
      </div>

      <p v-if="assistant.error" class="error assistant-error">{{ assistant.error }}</p>

      <form class="assistant-composer" @submit.prevent="send">
        <textarea
          v-model="draft"
          rows="3"
          :disabled="!hasWorkspace || !hasGenerationModel || assistant.streaming"
          placeholder="向你的知识库提问…"
          @keydown="keydown"
        />
        <div class="assistant-composer-actions">
          <small class="muted">Enter 发送 · Shift + Enter 换行</small>
          <button type="submit" :disabled="!canSend">
            {{ assistant.streaming ? "正在回答…" : "发送" }}
          </button>
        </div>
      </form>
    </div>

    <DocumentInspector
      :open="sourceOpen"
      :loading="sourceLoading"
      :inspector="sourceInspector"
      :error="sourceError"
      initial-tab="chunks"
      :focus-chunk-index="sourceChunkIndex"
      @close="sourceOpen = false"
    />
  </section>
</template>

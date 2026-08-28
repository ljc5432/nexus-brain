<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";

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
  if (event.key === "Enter" && !event.shiftKey) {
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
          <p class="eyebrow">WORKSPACE ASSISTANT</p>
          <strong>{{ workspaceName ?? "No workspace" }}</strong>
        </div>
        <button
          type="button"
          class="small"
          :disabled="!hasWorkspace || assistant.streaming"
          @click="assistant.createConversation()"
        >
          New
        </button>
      </div>

      <div class="assistant-conversations">
        <p v-if="assistant.loading" class="muted">Loading conversations…</p>
        <p v-else-if="assistant.conversations.length === 0" class="empty-copy">
          Start a conversation grounded in the current Workspace.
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
            aria-label="Archive conversation"
            title="Archive conversation"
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
          <h2>{{ assistant.activeConversation?.title ?? "New Workspace conversation" }}</h2>
          <p class="muted">
            Hybrid retrieval → context assembly → generation → validated citations.
          </p>
        </div>

        <div class="assistant-mode" role="group" aria-label="Assistant knowledge mode">
          <button
            type="button"
            class="secondary small"
            :class="{ active: assistant.mode === 'knowledge_only' }"
            :disabled="assistant.streaming"
            @click="assistant.mode = 'knowledge_only'"
          >
            Knowledge Only
          </button>
          <button
            type="button"
            class="secondary small"
            :class="{ active: assistant.mode === 'knowledge_plus_model' }"
            :disabled="assistant.streaming"
            @click="assistant.mode = 'knowledge_plus_model'"
          >
            Knowledge + Model
          </button>
        </div>
      </header>

      <div v-if="!hasWorkspace" class="assistant-empty">
        Select a Workspace before starting a conversation.
      </div>
      <div v-else-if="!hasGenerationModel" class="assistant-empty">
        Configure a default generation model in Models before using Workspace Assistant.
      </div>

      <div v-else class="assistant-messages">
        <div v-if="assistant.messages.length === 0" class="assistant-welcome">
          <p class="eyebrow">GROUNDED CHAT</p>
          <h3>Ask about the documents in this Workspace.</h3>
          <p>
            Knowledge Only refuses unsupported answers. Knowledge + Model clearly separates
            Workspace evidence from model background knowledge.
          </p>
        </div>

        <article
          v-for="message in assistant.messages"
          :key="message.id"
          class="assistant-message"
          :class="message.role"
        >
          <div class="assistant-message-meta">
            <strong>{{ message.role === "user" ? "You" : "Nexus-Brain" }}</strong>
            <span v-if="message.role === 'assistant'">{{ message.mode.replaceAll("_", " ") }}</span>
            <span v-if="message.status === 'pending'">streaming…</span>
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
              <span>· chunk {{ citation.chunk_index }}</span>
            </button>
          </div>
        </article>
        <div ref="messagesEnd" />
      </div>

      <div v-if="assistant.retrieval" class="assistant-retrieval-strip">
        <span :class="{ weak: !assistant.retrieval.has_workspace_evidence }">
          {{
            assistant.retrieval.has_workspace_evidence
              ? "Workspace evidence found"
              : "No reliable Workspace evidence"
          }}
        </span>
        <span>Dense {{ assistant.retrieval.dense_candidates }}</span>
        <span>FTS5 {{ assistant.retrieval.lexical_candidates }}</span>
        <span>Fused {{ assistant.retrieval.fused_candidates }}</span>
        <span>{{ assistant.retrieval.total_ms }} ms</span>
        <span v-if="assistant.retrieval.query_understanding.used_history">follow-up rewritten</span>
      </div>

      <p v-if="assistant.error" class="error assistant-error">{{ assistant.error }}</p>

      <form class="assistant-composer" @submit.prevent="send">
        <textarea
          v-model="draft"
          rows="3"
          :disabled="!hasWorkspace || !hasGenerationModel || assistant.streaming"
          placeholder="Ask a question about this Workspace…"
          @keydown="keydown"
        />
        <div class="assistant-composer-actions">
          <small class="muted">Enter to send · Shift+Enter for a new line</small>
          <button type="submit" :disabled="!canSend">
            {{ assistant.streaming ? "Working…" : "Send" }}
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

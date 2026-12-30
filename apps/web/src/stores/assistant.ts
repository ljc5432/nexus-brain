import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { localApiRequest, localApiStream } from "../api/localApi";
import type {
  AssistantMode,
  AssistantRetrieval,
  AssistantStreamEvent,
  Conversation,
  ConversationListResponse,
  ConversationMessage,
  ConversationThread,
} from "../types/assistant";

function localMessage(
  role: "user" | "assistant",
  conversationId: string,
  workspaceId: string,
  content: string,
  mode: AssistantMode,
): ConversationMessage {
  const now = new Date().toISOString();
  return {
    id: `local-${role}-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    conversation_id: conversationId,
    workspace_id: workspaceId,
    role,
    status: role === "assistant" ? "pending" : "completed",
    mode,
    content,
    original_query: role === "user" ? content : null,
    retrieval_query: role === "user" ? content : null,
    generation_model_id: null,
    error_code: null,
    citations: [],
    created_at: now,
    updated_at: now,
  };
}

export const useAssistantStore = defineStore("assistant", () => {
  const workspaceId = ref<string | null>(null);
  const conversations = ref<Conversation[]>([]);
  const activeConversationId = ref<string | null>(null);
  const messages = ref<ConversationMessage[]>([]);
  const mode = ref<AssistantMode>("knowledge_only");
  const streaming = ref(false);
  const loading = ref(false);
  const error = ref<string | null>(null);
  const retrieval = ref<AssistantRetrieval | null>(null);

  const activeConversation = computed(
    () => conversations.value.find((item) => item.id === activeConversationId.value) ?? null,
  );

  async function initialize(nextWorkspaceId: string | null): Promise<void> {
    workspaceId.value = nextWorkspaceId;
    conversations.value = [];
    activeConversationId.value = null;
    messages.value = [];
    retrieval.value = null;
    error.value = null;
    if (!nextWorkspaceId) return;

    loading.value = true;
    try {
      const id = encodeURIComponent(nextWorkspaceId);
      const result = await localApiRequest<ConversationListResponse>(
        "GET",
        `/api/v1/conversations?workspace_id=${id}`,
      );
      conversations.value = result.items;
      if (result.items.length > 0) {
        await selectConversation(result.items[0].id);
      }
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function refreshConversations(): Promise<void> {
    if (!workspaceId.value) return;
    const id = encodeURIComponent(workspaceId.value);
    const result = await localApiRequest<ConversationListResponse>(
      "GET",
      `/api/v1/conversations?workspace_id=${id}`,
    );
    conversations.value = result.items;
  }

  async function createConversation(): Promise<Conversation> {
    if (!workspaceId.value) throw new Error("Select a workspace before starting a conversation.");
    const conversation = await localApiRequest<Conversation>("POST", "/api/v1/conversations", {
      workspace_id: workspaceId.value,
    });
    conversations.value = [conversation, ...conversations.value];
    activeConversationId.value = conversation.id;
    messages.value = [];
    retrieval.value = null;
    return conversation;
  }

  async function selectConversation(conversationId: string): Promise<void> {
    if (streaming.value) return;
    loading.value = true;
    error.value = null;
    try {
      const thread = await localApiRequest<ConversationThread>(
        "GET",
        `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
      );
      activeConversationId.value = conversationId;
      messages.value = thread.messages;
      retrieval.value = null;
      conversations.value = conversations.value.map((item) =>
        item.id === thread.conversation.id ? thread.conversation : item,
      );
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function archiveConversation(conversationId: string): Promise<void> {
    if (streaming.value) return;
    await localApiRequest<null>(
      "DELETE",
      `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
    );
    conversations.value = conversations.value.filter((item) => item.id !== conversationId);
    if (activeConversationId.value === conversationId) {
      const next = conversations.value[0] ?? null;
      activeConversationId.value = next?.id ?? null;
      messages.value = [];
      retrieval.value = null;
      if (next) await selectConversation(next.id);
    }
  }

  async function send(query: string): Promise<void> {
    const text = query.trim();
    if (!text || streaming.value) return;
    if (!workspaceId.value) throw new Error("Select a workspace before sending a message.");
    streaming.value = true;
    let assistant: ReturnType<typeof localMessage> | null = null;
    try {
      if (!activeConversationId.value) await createConversation();

      const conversationId = activeConversationId.value;
      if (!conversationId) throw new Error("Conversation could not be created.");

      error.value = null;
      retrieval.value = null;

      const user = localMessage("user", conversationId, workspaceId.value, text, mode.value);
      assistant = localMessage("assistant", conversationId, workspaceId.value, "", mode.value);
      const userIndex = messages.value.length;
      const assistantIndex = userIndex + 1;
      messages.value = [...messages.value, user, assistant];

      await localApiStream<AssistantStreamEvent>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages/stream`,
        {
          query: text,
          mode: mode.value,
          retrieval_strategy: "strong",
        },
        (event) => {
          const currentUser = messages.value[userIndex];
          const currentAssistant = messages.value[assistantIndex];

          if (!currentUser || !currentAssistant) return;

          if (event.type === "started") {
            if (event.user_message_id) currentUser.id = event.user_message_id;
            if (event.assistant_message_id) currentAssistant.id = event.assistant_message_id;
          } else if (event.type === "retrieval" && event.retrieval) {
            retrieval.value = event.retrieval;
          } else if (event.type === "delta" && event.delta) {
            currentAssistant.content += event.delta;
          } else if (
            (event.type === "completed" || event.type === "no_evidence") &&
            event.message
          ) {
            messages.value[assistantIndex] = event.message;
          } else if (event.type === "error") {
            currentAssistant.status = "failed";
            currentAssistant.error_code = event.code;
            error.value = event.message_text ?? event.code ?? "Assistant request failed.";
          }
        },
      );
      await refreshConversations();
      const thread = await localApiRequest<ConversationThread>(
        "GET", `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
      );
      if (activeConversationId.value === conversationId) messages.value = thread.messages;
    } catch (reason) {
      if (assistant) assistant.status = "failed";
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      streaming.value = false;
    }
  }

  return {
    workspaceId,
    conversations,
    activeConversationId,
    activeConversation,
    messages,
    mode,
    streaming,
    loading,
    error,
    retrieval,
    initialize,
    refreshConversations,
    createConversation,
    selectConversation,
    archiveConversation,
    send,
  };
});

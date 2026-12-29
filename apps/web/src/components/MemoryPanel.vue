<script setup lang="ts">
import { computed, reactive } from "vue";

import { useMemoryStore } from "../stores/memory";
import type { MemoryScopeType, MemoryType } from "../types/memory";

defineProps<{
  workspaceName: string | null;
  hasWorkspace: boolean;
}>();

type MemoryDraft = {
  content: string;
  memoryType: MemoryType;
  scopeType: MemoryScopeType;
};

const memory = useMemoryStore();
const drafts = reactive<Record<string, MemoryDraft>>({});
const editing = reactive<Record<string, boolean>>({});

const memoryGroups = computed(() =>
  (["preference", "working_context", "goal", "decision"] as const).map((type) => ({
    type,
    items: memory.memories.filter((item) => item.memory_type === type),
  })),
);

function draftFor(
  id: string,
  content: string,
  memoryType: MemoryType,
  scopeType: MemoryScopeType,
): MemoryDraft {
  if (!drafts[id]) drafts[id] = { content, memoryType, scopeType };
  return drafts[id]!;
}

function beginEdit(id: string, content: string, memoryType: MemoryType, scopeType: MemoryScopeType): void {
  drafts[id] = { content, memoryType, scopeType };
  editing[id] = true;
}

async function saveMemory(id: string): Promise<void> {
  const draft = drafts[id];
  if (!draft) return;
  await memory.updateMemory(id, draft.content, draft.memoryType, draft.scopeType);
  editing[id] = false;
}

function labelType(value: MemoryType): string {
  return {
    preference: "Preference",
    working_context: "Working context",
    goal: "Goal",
    decision: "Decision",
  }[value];
}
</script>

<template>
  <section class="memory-panel panel-card">
    <header class="panel-header memory-header">
      <div>
        <p class="eyebrow">工作区记忆</p>
        <h2>让经验沉淀下来</h2>
        <p class="muted">
          {{ workspaceName ?? "未选择工作区" }} · 每完成 {{ memory.rollupTurnInterval }} 轮对话整理一次摘要
        </p>
      </div>
      <button type="button" class="secondary" :disabled="memory.loading || !hasWorkspace" @click="memory.refresh">
        刷新
      </button>
    </header>

    <div v-if="!hasWorkspace" class="empty-state">
      请先选择工作区，再查看记忆。
    </div>

    <template v-else>
      <div class="memory-safety-note">
        <strong>记忆的使用边界</strong>
        <span>建议需经你确认后才会生效。记忆用于补充个人上下文，不作为工作区证据或引用来源。</span>
      </div>

      <section class="memory-section">
        <div class="memory-section-title">
          <div>
            <h3>待确认的记忆建议</h3>
            <p class="muted">对话整理时生成建议，你可以确认、编辑或拒绝。</p>
          </div>
          <span class="count-pill">{{ memory.pendingCandidates.length }}</span>
        </div>

        <div v-if="memory.pendingCandidates.length === 0" class="empty-state compact">
          暂无待确认的记忆建议。
        </div>

        <article v-for="candidate in memory.pendingCandidates" :key="candidate.id" class="memory-card pending">
          <div class="memory-card-meta">
            <span>{{ labelType(candidate.memory_type) }}</span>
            <span>{{ candidate.scope_type === "user_global" ? "Global" : "Workspace" }}</span>
            <span>{{ Math.round(candidate.confidence * 100) }}% confidence</span>
          </div>
          <textarea
            v-model="draftFor(candidate.id, candidate.content, candidate.memory_type, candidate.scope_type).content"
            rows="3"
          />
          <p class="memory-reason">{{ candidate.reason }}</p>
          <div class="memory-controls">
            <select v-model="draftFor(candidate.id, candidate.content, candidate.memory_type, candidate.scope_type).memoryType">
              <option value="preference">Preference</option>
              <option value="working_context">Working context</option>
              <option value="goal">Goal</option>
              <option value="decision">Decision</option>
            </select>
            <select v-model="draftFor(candidate.id, candidate.content, candidate.memory_type, candidate.scope_type).scopeType">
              <option value="workspace">Workspace</option>
              <option value="user_global">Global</option>
            </select>
            <button
              type="button"
              @click="memory.confirmCandidate(
                candidate.id,
                draftFor(candidate.id, candidate.content, candidate.memory_type, candidate.scope_type).content,
                draftFor(candidate.id, candidate.content, candidate.memory_type, candidate.scope_type).memoryType,
                draftFor(candidate.id, candidate.content, candidate.memory_type, candidate.scope_type).scopeType,
              )"
            >
              Remember
            </button>
            <button type="button" class="secondary danger" @click="memory.rejectCandidate(candidate.id)">Reject</button>
          </div>
        </article>
      </section>

      <section class="memory-section">
        <div class="memory-section-title">
          <div>
            <h3>已确认的记忆</h3>
            <p class="muted">只有已确认的有效记忆可以用于后续对话。</p>
          </div>
          <span class="count-pill">{{ memory.memories.length }}</span>
        </div>

        <div v-if="memory.memories.length === 0" class="empty-state compact">
          暂无已确认的记忆。
        </div>

        <template v-for="group in memoryGroups" :key="group.type">
          <div v-if="group.items.length" class="memory-group">
            <h4>{{ labelType(group.type) }}</h4>
            <article v-for="item in group.items" :key="item.id" class="memory-card">
              <div class="memory-card-meta">
                <span>{{ item.scope_type === "user_global" ? "Global" : "Workspace" }}</span>
                <span v-if="item.last_used_at">Used {{ new Date(item.last_used_at).toLocaleString() }}</span>
                <span v-else>Not injected yet</span>
              </div>

              <template v-if="editing[item.id]">
                <textarea
                  v-model="draftFor(item.id, item.content, item.memory_type, item.scope_type).content"
                  rows="3"
                />
                <div class="memory-controls">
                  <select v-model="draftFor(item.id, item.content, item.memory_type, item.scope_type).memoryType">
                    <option value="preference">Preference</option>
                    <option value="working_context">Working context</option>
                    <option value="goal">Goal</option>
                    <option value="decision">Decision</option>
                  </select>
                  <select v-model="draftFor(item.id, item.content, item.memory_type, item.scope_type).scopeType">
                    <option value="workspace">Workspace</option>
                    <option value="user_global">Global</option>
                  </select>
                  <button type="button" @click="saveMemory(item.id)">Save revision</button>
                  <button type="button" class="secondary" @click="editing[item.id] = false">Cancel</button>
                </div>
              </template>
              <template v-else>
                <p class="memory-content">{{ item.content }}</p>
                <div class="memory-controls">
                  <button
                    type="button"
                    class="secondary"
                    @click="beginEdit(item.id, item.content, item.memory_type, item.scope_type)"
                  >
                    Edit
                  </button>
                  <button type="button" class="secondary danger" @click="memory.deleteMemory(item.id)">Delete</button>
                </div>
              </template>
            </article>
          </div>
        </template>
      </section>

      <section class="memory-section">
        <div class="memory-section-title">
          <div>
            <h3>最近会话摘要</h3>
            <p class="muted">摘要仅针对当前会话，不作为长期记忆。</p>
          </div>
          <span class="count-pill">{{ memory.summaries.length }}</span>
        </div>
        <div v-if="memory.summaries.length === 0" class="empty-state compact">
          完成前 5 轮对话后显示摘要。
        </div>
        <details v-for="summary in memory.summaries" :key="summary.id" class="summary-card">
          <summary>
            Conversation {{ summary.conversation_id.slice(0, 8) }} · v{{ summary.version }} ·
            {{ summary.covered_turn_count }} turns covered
          </summary>
          <p>{{ summary.summary }}</p>
        </details>
      </section>
    </template>

    <p v-if="memory.error" class="error">{{ memory.error }}</p>
  </section>
</template>

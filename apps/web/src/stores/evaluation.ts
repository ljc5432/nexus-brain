import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { localApiRequest } from "../api/localApi";
import type {
  EvalCaseBinding,
  EvalComparison,
  EvalDatasetSummary,
  EvalRun,
  EvalRunDetail,
  FeedbackCandidate,
} from "../types/evaluation";

export const useEvaluationStore = defineStore("evaluation", () => {
  const workspaceId = ref<string | null>(null);
  const datasets = ref<EvalDatasetSummary[]>([]);
  const runs = ref<EvalRun[]>([]);
  const activeRunId = ref<string | null>(null);
  const detail = ref<EvalRunDetail | null>(null);
  const comparison = ref<EvalComparison | null>(null);
  const feedback = ref<FeedbackCandidate[]>([]);
  const loading = ref(false);
  const running = ref(false);
  const error = ref<string | null>(null);

  const aggregateMetrics = computed(
    () => detail.value?.metrics.filter((item) => item.scope === "aggregate") ?? [],
  );

  async function initialize(nextWorkspaceId: string | null): Promise<void> {
    workspaceId.value = nextWorkspaceId;
    loading.value = true;
    error.value = null;
    try {
      await Promise.all([refreshDatasets(), refreshRuns(), refreshFeedback()]);
      if (activeRunId.value && runs.value.some((item) => item.id === activeRunId.value)) {
        await selectRun(activeRunId.value);
      } else if (runs.value[0]) {
        await selectRun(runs.value[0].id);
      } else {
        activeRunId.value = null;
        detail.value = null;
      }
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
    } finally {
      loading.value = false;
    }
  }

  async function refreshDatasets(): Promise<void> {
    datasets.value = await localApiRequest<EvalDatasetSummary[]>("GET", "/api/v1/evaluation/datasets");
  }

  async function refreshRuns(): Promise<void> {
    runs.value = await localApiRequest<EvalRun[]>("GET", "/api/v1/evaluation/runs?limit=50");
  }

  async function refreshFeedback(): Promise<void> {
    if (!workspaceId.value) {
      feedback.value = [];
      return;
    }
    const workspace = encodeURIComponent(workspaceId.value);
    feedback.value = await localApiRequest<FeedbackCandidate[]>(
      "GET",
      `/api/v1/evaluation/feedback?workspace_id=${workspace}&limit=100`,
    );
  }

  async function refresh(): Promise<void> {
    await Promise.all([refreshDatasets(), refreshRuns(), refreshFeedback()]);
    if (activeRunId.value) await selectRun(activeRunId.value);
  }

  async function selectRun(runId: string): Promise<void> {
    activeRunId.value = runId;
    detail.value = await localApiRequest<EvalRunDetail>(
      "GET",
      `/api/v1/evaluation/runs/${encodeURIComponent(runId)}`,
    );
  }

  async function runEvaluation(payload: {
    dataset_id: string;
    version: string | null;
    label: string | null;
    baseline_run_id: string | null;
    strict_gate: boolean;
    code_revision: string;
    bindings: Record<string, EvalCaseBinding>;
  }): Promise<void> {
    running.value = true;
    error.value = null;
    try {
      const result = await localApiRequest<{ run_id: string }>("POST", "/api/v1/evaluation/runs", {
        ...payload,
        snapshot_config: {},
      });
      await refreshRuns();
      await selectRun(result.run_id);
    } catch (reason) {
      error.value = reason instanceof Error ? reason.message : String(reason);
      throw reason;
    } finally {
      running.value = false;
    }
  }

  async function compare(baselineRunId: string, candidateRunId: string): Promise<void> {
    comparison.value = await localApiRequest<EvalComparison>("POST", "/api/v1/evaluation/compare", {
      baseline_run_id: baselineRunId,
      candidate_run_id: candidateRunId,
    });
  }

  async function createFeedback(payload: {
    source_type: FeedbackCandidate["source_type"];
    source_run_id: string;
    rating: FeedbackCandidate["rating"];
    reason: string;
    proposed_case: FeedbackCandidate["proposed_case"];
  }): Promise<void> {
    if (!workspaceId.value) throw new Error("Select a workspace before recording feedback.");
    await localApiRequest<FeedbackCandidate>("POST", "/api/v1/evaluation/feedback", {
      workspace_id: workspaceId.value,
      ...payload,
    });
    await refreshFeedback();
  }

  async function reviewFeedback(
    candidateId: string,
    decision: "confirm" | "reject",
    confirmedCase: FeedbackCandidate["confirmed_case"],
    reviewerNote: string | null,
  ): Promise<void> {
    if (!workspaceId.value) throw new Error("Select a workspace before reviewing feedback.");
    const workspace = encodeURIComponent(workspaceId.value);
    await localApiRequest<FeedbackCandidate>(
      "POST",
      `/api/v1/evaluation/feedback/${encodeURIComponent(candidateId)}/review?workspace_id=${workspace}`,
      {
        decision,
        confirmed_case: decision === "confirm" ? confirmedCase : null,
        reviewer_note: reviewerNote,
      },
    );
    await refreshFeedback();
  }

  return {
    workspaceId,
    datasets,
    runs,
    activeRunId,
    detail,
    comparison,
    feedback,
    aggregateMetrics,
    loading,
    running,
    error,
    initialize,
    refresh,
    selectRun,
    runEvaluation,
    compare,
    createFeedback,
    reviewFeedback,
  };
});

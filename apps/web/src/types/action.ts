export type ActionRunStatus =
  | "pending"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "cancelled";

export type ActionStepStatus =
  | "pending"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "cancelled";

export type ToolCallStatus =
  | "pending"
  | "waiting_approval"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "rejected"
  | "denied";

export type ToolRisk = "read" | "write" | "destructive" | "external";
export type ToolPolicyDecision = "allow" | "approval_required" | "deny";
export type ApprovalDecision = "approve" | "reject" | "edit";

export interface ActionPlanStep {
  objective: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  reason: string;
  success_criteria: string;
}

export interface PersistedActionPlan {
  revision: number;
  plan: {
    summary: string;
    steps: ActionPlanStep[];
  };
  replan_reason: string | null;
}

export interface ActionRun {
  id: string;
  workspace_id: string;
  goal: string;
  status: ActionRunStatus;
  current_step: string | null;
  generation_model_id: string | null;
  plan: PersistedActionPlan | null;
  cancel_requested: boolean;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  completed_at: string | null;
}

export interface ActionStep {
  id: string;
  run_id: string;
  step_key: string;
  status: ActionStepStatus;
  attempt_no: number;
  started_at: string | null;
  completed_at: string | null;
  error_code: string | null;
  metadata: Record<string, unknown> | null;
}

export interface ToolCall {
  id: string;
  run_id: string;
  step_id: string | null;
  workspace_id: string;
  tool_name: string;
  risk: ToolRisk;
  arguments: Record<string, unknown>;
  args_hash: string;
  idempotency_key: string;
  status: ToolCallStatus;
  attempt_no: number;
  policy_decision: ToolPolicyDecision | null;
  policy_reason: string | null;
  result: Record<string, unknown> | null;
  result_ref: string | null;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface ActionApproval {
  id: string;
  run_id: string;
  tool_call_id: string;
  workspace_id: string;
  status: "pending" | "resolved";
  decision: ApprovalDecision | null;
  risk: ToolRisk;
  reason: string;
  affected_resource: string | null;
  requested_arguments: Record<string, unknown>;
  resolved_arguments: Record<string, unknown> | null;
  requested_at: string;
  decided_at: string | null;
}

export interface ActionRunDetail {
  run: ActionRun;
  steps: ActionStep[];
  tool_calls: ToolCall[];
  approvals: ActionApproval[];
}

export interface ToolDescriptor {
  name: string;
  source: "builtin" | "mcp";
  provider: string | null;
  description: string;
  risk: ToolRisk;
  permissions: string[];
  timeout_seconds: number;
  idempotency: "read_only" | "keyed" | "none";
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
}

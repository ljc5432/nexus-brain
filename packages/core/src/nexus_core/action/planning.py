from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.action.prompts import build_action_plan_prompt, build_action_replan_prompt
from nexus_core.action.registry import ToolRegistry
from nexus_core.action.repository import (
    ActionRunRepository,
    ActionStepRepository,
    ToolCallRepository,
)
from nexus_core.action.schemas import ActionPlanOutput, PersistedActionPlan, ToolRisk
from nexus_core.errors import ApiError
from nexus_core.model_gateway import ModelGatewayRuntime, ModelService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ActionRunModel,
    ActionStepModel,
    ModelProfileModel,
    ModelSettingsModel,
    utc_now,
)

PLAN_STEP_KEY = "plan_action"
MAX_PLAN_REVISIONS = 1


@dataclass(frozen=True, slots=True)
class PlanningResult:
    persisted: PersistedActionPlan
    step_id: str


class ActionPlanningCoordinator:
    """Fail-closed structured planning for registered ActionGraph tools only."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        registry: ToolRegistry,
    ) -> None:
        self.storage = storage
        self.model_runtime = model_runtime
        self.registry = registry

    async def ensure_plan(self, run_id: str) -> PersistedActionPlan:
        existing = self.load_plan(run_id)
        if existing is not None:
            return existing
        return (await self._generate(run_id, revision=0, reason=None)).persisted

    async def replan(self, run_id: str, *, reason: str) -> PersistedActionPlan:
        previous = self.load_plan(run_id)
        if previous is None:
            raise ApiError(
                code="ACTION_PLAN_NOT_READY",
                message="Action replan requires a persisted prior plan.",
                status_code=409,
            )
        if previous.revision >= MAX_PLAN_REVISIONS:
            raise ApiError(
                code="ACTION_REPLAN_EXHAUSTED",
                message="The bounded ActionGraph replan limit has been exhausted.",
                status_code=409,
            )
        return (
            await self._generate(run_id, revision=previous.revision + 1, reason=reason)
        ).persisted

    def load_plan(self, run_id: str) -> PersistedActionPlan | None:
        with self.storage.session() as session:
            run = ActionRunRepository(session).get(run_id)
            if run is None:
                raise ApiError(
                    code="ACTION_RUN_NOT_FOUND",
                    message="The action run does not exist.",
                    status_code=404,
                )
            if not run.plan_json:
                return None
            return PersistedActionPlan.model_validate_json(run.plan_json)

    async def _generate(
        self,
        run_id: str,
        *,
        revision: int,
        reason: str | None,
    ) -> PlanningResult:
        goal, model_id, step_id, previous, completed = self._begin_step(
            run_id,
            revision=revision,
        )
        tools = self.registry.list_descriptors()
        if revision == 0:
            prompt = build_action_plan_prompt(goal, tools)
        else:
            if previous is None or reason is None:
                raise RuntimeError("Action replan state is incomplete.")
            prompt = build_action_replan_prompt(
                goal,
                tools,
                previous,
                reason=reason,
                completed_tool_summaries=completed,
            )

        output: ActionPlanOutput | None = None
        last_error: ApiError | None = None
        for planner_attempt in range(2):
            attempt_prompt = prompt
            if planner_attempt:
                attempt_prompt += (
                    "\nREPAIR: The previous structured response was invalid. Return only one "
                    "schema-valid JSON object using registered tools and exact executable "
                    "arguments."
                )
            try:
                with self.storage.session() as session:
                    generated = await ModelService(session, self.model_runtime).generate_structured(
                        model_id=model_id,
                        input_text=attempt_prompt,
                        response_model=ActionPlanOutput,
                        max_output_tokens=4096,
                        temperature=0.0,
                        schema_name="action_plan",
                    )
                self._validate_plan(generated.output, completed=completed)
                output = generated.output
                break
            except ApiError as error:
                last_error = error
                if error.code not in {
                    "MODEL_STRUCTURED_OUTPUT_EMPTY",
                    "MODEL_STRUCTURED_OUTPUT_INVALID",
                    "ACTION_PLAN_TOOL_INVALID",
                    "ACTION_PLAN_ARGUMENTS_INVALID",
                    "ACTION_PLAN_DUPLICATE_SIDE_EFFECT",
                }:
                    self._fail_step(run_id, step_id, error.code)
                    raise

        if output is None:
            error_code = "ACTION_PLAN_INVALID"
            if last_error is not None:
                error_code = last_error.code
            self._fail_step(run_id, step_id, error_code)
            raise ApiError(
                code="ACTION_PLAN_INVALID",
                message="The action planner could not produce a safe executable plan.",
                status_code=502,
                details={"cause": error_code, "tool_execution_count": 0},
            )

        persisted = PersistedActionPlan(revision=revision, plan=output, replan_reason=reason)
        self._persist(run_id, step_id, persisted)
        return PlanningResult(persisted=persisted, step_id=step_id)

    def _begin_step(
        self,
        run_id: str,
        *,
        revision: int,
    ) -> tuple[str, str, str, PersistedActionPlan | None, list[dict[str, object]]]:
        now = utc_now()
        with self.storage.session() as session:
            runs = ActionRunRepository(session)
            run = runs.get(run_id)
            if run is None:
                raise ApiError(
                    code="ACTION_RUN_NOT_FOUND",
                    message="The action run does not exist.",
                    status_code=404,
                )
            model_id = self._resolve_model_id(session, run)
            previous = (
                None
                if not run.plan_json
                else PersistedActionPlan.model_validate_json(run.plan_json)
            )
            calls = ToolCallRepository(session).list_for_run(run_id)
            completed: list[dict[str, object]] = [
                {
                    "tool_name": call.tool_name,
                    "args_hash": call.args_hash,
                    "result_ref": call.result_ref,
                }
                for call in calls
                if call.status == "completed"
            ]
            steps = ActionStepRepository(session)
            step_key = f"{PLAN_STEP_KEY}:r{revision}"
            step = ActionStepModel(
                id=str(uuid4()),
                run_id=run_id,
                step_key=step_key,
                status="running",
                attempt_no=steps.next_attempt_no(run_id, step_key),
                started_at=now,
                completed_at=None,
                error_code=None,
                metadata_json=None,
            )
            steps.add(step)
            run.current_step = step_key
            run.updated_at = now
            session.commit()
            return run.goal, model_id, step.id, previous, completed

    def _validate_plan(
        self,
        plan: ActionPlanOutput,
        *,
        completed: list[dict[str, object]],
    ) -> None:
        completed_side_effects = {
            (str(item["tool_name"]), str(item["args_hash"]))
            for item in completed
            if self.registry.require(str(item["tool_name"])).risk != ToolRisk.READ
        }
        for item in plan.steps:
            try:
                contract = self.registry.require(item.tool_name)
            except ApiError as error:
                raise ApiError(
                    code="ACTION_PLAN_TOOL_INVALID",
                    message="The planner selected an unregistered tool.",
                    status_code=502,
                    details={"tool_name": item.tool_name},
                ) from error
            try:
                validated = self.registry.validate_input(item.tool_name, item.arguments)
            except ApiError as error:
                raise ApiError(
                    code="ACTION_PLAN_ARGUMENTS_INVALID",
                    message="The planner produced arguments that do not match the tool contract.",
                    status_code=502,
                    details={"tool_name": item.tool_name},
                ) from error
            args_hash = hashlib.sha256(
                json.dumps(
                    validated.model_dump(mode="json", exclude_unset=True),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if (
                contract.risk != ToolRisk.READ
                and (item.tool_name, args_hash) in completed_side_effects
            ):
                raise ApiError(
                    code="ACTION_PLAN_DUPLICATE_SIDE_EFFECT",
                    message="A replan attempted to repeat an already completed side effect.",
                    status_code=502,
                    details={"tool_name": item.tool_name},
                )

    def _persist(self, run_id: str, step_id: str, plan: PersistedActionPlan) -> None:
        now = utc_now()
        with self.storage.session() as session:
            run = ActionRunRepository(session).get(run_id)
            step = session.get(ActionStepModel, step_id)
            if run is None or step is None:
                raise RuntimeError("Action planning state disappeared before persistence.")
            run.plan_json = plan.model_dump_json()
            run.current_step = f"plan.ready:r{plan.revision}"
            run.updated_at = now
            run.error_code = None
            step.status = "completed"
            step.completed_at = now
            step.metadata_json = json.dumps({"revision": plan.revision}, sort_keys=True)
            session.commit()

    def _fail_step(self, run_id: str, step_id: str, error_code: str) -> None:
        now = utc_now()
        with self.storage.session() as session:
            run = ActionRunRepository(session).get(run_id)
            step = session.get(ActionStepModel, step_id)
            if step is not None:
                step.status = "failed"
                step.completed_at = now
                step.error_code = error_code
            if run is not None:
                run.error_code = error_code
                run.updated_at = now
            session.commit()

    @staticmethod
    def _resolve_model_id(session: Session, run: ActionRunModel) -> str:
        # Kept local to ActionGraph so it does not depend on Research planning semantics.
        model_id = run.generation_model_id
        if model_id is None:
            settings = session.get(ModelSettingsModel, 1)
            model_id = None if settings is None else settings.default_generation_model_id
        if model_id is None:
            raise ApiError(
                code="MODEL_DEFAULT_NOT_CONFIGURED",
                message="No default generation model is configured for ActionGraph planning.",
                status_code=409,
            )
        model = session.get(ModelProfileModel, model_id)
        if model is None or not model.enabled:
            raise ApiError(
                code="MODEL_NOT_FOUND",
                message="The ActionGraph generation model does not exist or is disabled.",
                status_code=404,
            )
        if not model.can_generate or not model.can_structured_output:
            raise ApiError(
                code="MODEL_STRUCTURED_OUTPUT_UNSUPPORTED",
                message="The ActionGraph generation model must support structured output.",
                status_code=409,
            )
        return model_id

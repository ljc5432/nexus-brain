from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import aiosqlite
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from nexus_core.action import ToolRegistry, build_builtin_tool_registry
from nexus_core.action.orchestration import ActionExecutionCoordinator
from nexus_core.action.planning import ActionPlanningCoordinator
from nexus_core.action.repository import ActionRunRepository
from nexus_core.errors import ApiError
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.observability import record_event
from nexus_core.paths import AppPaths
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ActionRunModel, utc_now

from nexus_agent_runtime.action_graph.contracts import checkpoint_config
from nexus_agent_runtime.action_graph.state import ActionState

_PLAN_NODE = "plan_action"
_SELECT_NODE = "select_tool"
_PREPARE_NODE = "validate_and_policy"
_APPROVAL_NODE = "approval_boundary"
_EXECUTE_NODE = "execute_and_verify"
_REPLAN_NODE = "bounded_replan"


class ActionGraphRuntime:
    """S9 durable ActionGraph with deterministic policy, HITL, and idempotent execution."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        vector_index: VectorIndex | None,
        app_paths: AppPaths,
        checkpoint_path: Path,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.storage = storage
        self.registry = registry or build_builtin_tool_registry()
        self.planning = ActionPlanningCoordinator(
            storage=storage,
            model_runtime=model_runtime,
            registry=self.registry,
        )
        self.execution = ActionExecutionCoordinator(
            storage=storage,
            registry=self.registry,
            model_runtime=model_runtime,
            vector_index=vector_index,
            app_paths=app_paths,
        )
        self.checkpoint_path = checkpoint_path
        self._connection: aiosqlite.Connection | None = None
        self._checkpointer: AsyncSqliteSaver | None = None
        self._graph: Any | None = None

    async def start(self) -> None:
        if self._graph is not None:
            return
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        connection = await aiosqlite.connect(str(self.checkpoint_path))
        serializer = JsonPlusSerializer(allowed_msgpack_modules=None)
        checkpointer = AsyncSqliteSaver(connection, serde=serializer)
        await checkpointer.setup()
        self._connection = connection
        self._checkpointer = checkpointer
        self._graph = self._build_graph(checkpointer)

    async def close(self) -> None:
        connection = self._connection
        self._graph = None
        self._checkpointer = None
        self._connection = None
        if connection is not None:
            await connection.close()

    async def has_checkpoint(self, run_id: str) -> bool:
        return await self._require_checkpointer().aget_tuple(checkpoint_config(run_id)) is not None

    async def execute(
        self,
        *,
        run_id: str,
        workspace_id: str,
        resume_from_interrupt: bool,
    ) -> ActionState:
        graph = self._require_graph()
        config = checkpoint_config(run_id)
        has_checkpoint = await self.has_checkpoint(run_id)
        if resume_from_interrupt and has_checkpoint:
            graph_input: object = Command(resume=True)
        elif has_checkpoint:
            graph_input = None
        else:
            graph_input = ActionState(
                run_id=run_id,
                workspace_id=workspace_id,
                tool_call_id=None,
                approval_id=None,
                last_error_code=None,
                result_ref=None,
            )
        result = await graph.ainvoke(graph_input, config=config)
        return cast(ActionState, result)

    def _build_graph(self, checkpointer: AsyncSqliteSaver) -> Any:
        builder = StateGraph(ActionState)
        builder.add_node(_PLAN_NODE, self._plan_node)
        builder.add_node(_SELECT_NODE, self._select_node)
        builder.add_node(_PREPARE_NODE, self._prepare_node)
        builder.add_node(_APPROVAL_NODE, self._approval_node)
        builder.add_node(_EXECUTE_NODE, self._execute_node)
        builder.add_node(_REPLAN_NODE, self._replan_node)
        builder.add_edge(START, _PLAN_NODE)
        return builder.compile(checkpointer=checkpointer)

    async def _plan_node(self, state: ActionState) -> ActionState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_PLAN_NODE):
            return Command(goto=END)
        plan = await self.planning.ensure_plan(run_id)
        record_event(
            "action.plan.completed",
            component="action",
            workspace_id=state.get("workspace_id"),
            operation_id=run_id,
            attributes={"revision": plan.revision, "step_count": len(plan.plan.steps)},
        )
        return Command(goto=_SELECT_NODE)

    async def _select_node(self, state: ActionState) -> ActionState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_SELECT_NODE):
            return Command(goto=END)
        try:
            selection = self.execution.next_planned_step(run_id)
        except ApiError as error:
            if error.code == "ACTION_STEP_TERMINAL_INCOMPLETE":
                return Command(
                    update=ActionState(last_error_code=error.code),
                    goto=_REPLAN_NODE,
                )
            raise
        if selection is None:
            self.execution.complete_run(run_id)
            record_event(
                "action.completed",
                component="action",
                workspace_id=state.get("workspace_id"),
                operation_id=run_id,
            )
            return Command(goto=END)
        record_event(
            "action.tool.selected",
            component="action",
            workspace_id=state.get("workspace_id"),
            operation_id=run_id,
            attributes={
                "revision": selection.revision,
                "ordinal": selection.ordinal,
                "tool_name": selection.step.tool_name,
            },
        )
        return Command(goto=_PREPARE_NODE)

    async def _prepare_node(self, state: ActionState) -> ActionState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_PREPARE_NODE):
            return Command(goto=END)
        try:
            selection = self.execution.next_planned_step(run_id)
        except ApiError as error:
            if error.code == "ACTION_STEP_TERMINAL_INCOMPLETE":
                return Command(
                    update=ActionState(last_error_code=error.code),
                    goto=_REPLAN_NODE,
                )
            raise
        if selection is None:
            return Command(goto=_SELECT_NODE)
        prepared = self.execution.prepare(run_id, selection)
        if prepared.outcome == "cancelled":
            return Command(goto=END)
        if prepared.outcome == "waiting_approval":
            return Command(
                update=ActionState(
                    tool_call_id=prepared.tool_call_id,
                    approval_id=prepared.approval_id,
                    last_error_code=None,
                ),
                goto=_APPROVAL_NODE,
            )
        if prepared.outcome in {"rejected", "denied"}:
            return Command(
                update=ActionState(
                    tool_call_id=prepared.tool_call_id,
                    approval_id=prepared.approval_id,
                    last_error_code=prepared.error_code,
                ),
                goto=_REPLAN_NODE,
            )
        return Command(
            update=ActionState(
                tool_call_id=prepared.tool_call_id,
                approval_id=prepared.approval_id,
                last_error_code=None,
            ),
            goto=_EXECUTE_NODE,
        )

    async def _approval_node(self, state: ActionState) -> ActionState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_APPROVAL_NODE, preserve_waiting=True):
            return Command(goto=END)
        approval_id = state.get("approval_id")
        if not approval_id:
            raise ApiError(
                code="ACTION_APPROVAL_STATE_INVALID",
                message="ActionGraph reached approval boundary without an approval id.",
                status_code=500,
            )
        interrupt(
            {
                "type": "action_approval_required",
                "run_id": run_id,
                "approval_id": approval_id,
                "tool_call_id": state.get("tool_call_id"),
            }
        )
        self._mark_approval_resumed(run_id, approval_id=approval_id)
        return Command(goto=_PREPARE_NODE)

    async def _execute_node(self, state: ActionState) -> ActionState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_EXECUTE_NODE):
            return Command(goto=END)
        tool_call_id = state.get("tool_call_id")
        if not tool_call_id:
            raise ApiError(
                code="ACTION_TOOL_CALL_STATE_INVALID",
                message="ActionGraph reached execution without a tool call id.",
                status_code=500,
            )
        try:
            result = await self.execution.execute(tool_call_id)
        except ApiError as error:
            if error.code == "ACTION_RUN_CANCELLED":
                return Command(goto=END)
            return Command(
                update=ActionState(last_error_code=error.code),
                goto=_REPLAN_NODE,
            )
        return Command(
            update=ActionState(
                result_ref=result.result_ref,
                last_error_code=None,
                approval_id=None,
            ),
            goto=_SELECT_NODE,
        )

    async def _replan_node(self, state: ActionState) -> ActionState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_REPLAN_NODE):
            return Command(goto=END)
        reason = state.get("last_error_code") or "ACTION_REPLAN_REQUIRED"
        plan = await self.planning.replan(run_id, reason=reason)
        record_event(
            "action.replanned",
            component="action",
            status="degraded",
            error_code=reason,
            workspace_id=state.get("workspace_id"),
            operation_id=run_id,
            attributes={"revision": plan.revision, "step_count": len(plan.plan.steps)},
        )
        return Command(
            update=ActionState(
                tool_call_id=None,
                approval_id=None,
                last_error_code=None,
            ),
            goto=_SELECT_NODE,
        )

    def _mark_approval_resumed(self, run_id: str, *, approval_id: str) -> None:
        with self.storage.session() as session:
            run = session.get(ActionRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="ACTION_RUN_NOT_FOUND",
                    message="The action run no longer exists.",
                    status_code=404,
                )
            run.status = "running"
            run.current_step = f"approval.resumed:{approval_id}"
            run.updated_at = utc_now()
            session.commit()

    def _control_guard(
        self,
        run_id: str,
        *,
        node: str,
        preserve_waiting: bool = False,
    ) -> bool:
        with self.storage.session() as session:
            run = session.get(ActionRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="ACTION_RUN_NOT_FOUND",
                    message="The action run no longer exists.",
                    status_code=404,
                )
            if run.cancel_requested:
                now = utc_now()
                ActionRunRepository(session).cancel_unfinished_children(run_id, now=now)
                run.status = "cancelled"
                run.current_step = "cancelled"
                run.completed_at = now
                run.error_code = None
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                session.commit()
                return False
            if preserve_waiting and run.status == "waiting_approval":
                return True
            run.status = "running"
            run.current_step = node
            run.updated_at = utc_now()
            session.commit()
            return True

    @staticmethod
    def _run_id(state: ActionState) -> str:
        run_id = state.get("run_id")
        if not run_id:
            raise ApiError(
                code="ACTION_STATE_INVALID",
                message="ActionGraph state is missing run identity.",
                status_code=500,
            )
        return run_id

    def _require_graph(self) -> Any:
        if self._graph is None:
            raise RuntimeError("ActionGraph runtime has not been started.")
        return self._graph

    def _require_checkpointer(self) -> AsyncSqliteSaver:
        if self._checkpointer is None:
            raise RuntimeError("ActionGraph runtime has not been started.")
        return self._checkpointer

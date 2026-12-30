from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import aiosqlite
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from nexus_core.errors import ApiError
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.observability import record_event
from nexus_core.research.assessment import ResearchAssessmentCoordinator
from nexus_core.research.citations import ResearchCitationValidator
from nexus_core.research.ledger import ResearchLedgerCoordinator
from nexus_core.research.planning import ResearchPlanningCoordinator
from nexus_core.research.repository import ResearchRunRepository
from nexus_core.research.retrieval import ResearchRetrievalCoordinator
from nexus_core.research.schemas import ResearchScopeOutput
from nexus_core.research.synthesis import ResearchSynthesisCoordinator
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ResearchRunModel, utc_now

from nexus_agent_runtime.research_graph.contracts import checkpoint_config
from nexus_agent_runtime.research_graph.state import ResearchState

_SCOPE_NODE = "scope_problem"
_DECOMPOSE_NODE = "decompose"
_PLANNING_BOUNDARY_NODE = "planning_boundary"
_RETRIEVE_NEXT_NODE = "retrieve_next_subquestion"
_EVIDENCE_BOUNDARY_NODE = "evidence_boundary"
_LEDGER_NODE = "build_evidence_ledger"
_LEDGER_BOUNDARY_NODE = "ledger_boundary"
_ASSESSMENT_NODE = "assess_evidence"
_SYNTHESIS_NODE = "synthesize_research_report"
_SYNTHESIS_BOUNDARY_NODE = "synthesis_boundary"
_CITATION_NODE = "validate_research_citations"
_REPORT_BOUNDARY_NODE = "report_boundary"


class ResearchGraphRuntime:
    """Durable S8 LangGraph runtime through Batch 6 reliability hardening."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        vector_index: VectorIndex | None,
        checkpoint_path: Path,
    ) -> None:
        self.storage = storage
        self.model_runtime = model_runtime
        self.checkpoint_path = checkpoint_path
        self.planning = ResearchPlanningCoordinator(
            storage=storage,
            model_runtime=model_runtime,
        )
        self.retrieval = ResearchRetrievalCoordinator(
            storage=storage,
            model_runtime=model_runtime,
            vector_index=vector_index,
        )
        self.ledger = ResearchLedgerCoordinator(
            storage=storage,
            model_runtime=model_runtime,
        )
        self.synthesis = ResearchSynthesisCoordinator(
            storage=storage,
            model_runtime=model_runtime,
        )
        self.citations = ResearchCitationValidator(storage=storage)
        self.assessment = ResearchAssessmentCoordinator(
            storage=storage, model_runtime=model_runtime
        )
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
        graph_connection = self._connection
        self._graph = None
        self._checkpointer = None
        self._connection = None
        if graph_connection is not None:
            await graph_connection.close()

    async def has_checkpoint(self, run_id: str) -> bool:
        checkpointer = self._require_checkpointer()
        return await checkpointer.aget_tuple(checkpoint_config(run_id)) is not None

    async def execute(
        self,
        *,
        run_id: str,
        workspace_id: str,
        conversation_id: str,
        resume_from_interrupt: bool,
    ) -> ResearchState:
        graph = self._require_graph()
        config = checkpoint_config(run_id)
        has_checkpoint = await self.has_checkpoint(run_id)

        if resume_from_interrupt and has_checkpoint:
            graph_input: object = Command(resume=True)
        elif has_checkpoint:
            graph_input = None
        else:
            graph_input = ResearchState(
                run_id=run_id,
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                sub_question_ids=[],
                evidence_ids=[],
                claim_ids=[],
                current_sub_question_id=None,
                report_id=None,
            )

        result = await graph.ainvoke(graph_input, config=config)
        return cast(ResearchState, result)

    def _build_graph(self, checkpointer: AsyncSqliteSaver) -> Any:
        builder = StateGraph(ResearchState)
        builder.add_node(_SCOPE_NODE, self._scope_node)
        builder.add_node(_DECOMPOSE_NODE, self._decompose_node)
        builder.add_node(_PLANNING_BOUNDARY_NODE, self._planning_boundary_node)
        builder.add_node(_RETRIEVE_NEXT_NODE, self._retrieve_next_node)
        builder.add_node(_EVIDENCE_BOUNDARY_NODE, self._evidence_boundary_node)
        builder.add_node(_LEDGER_NODE, self._ledger_node)
        builder.add_node(_ASSESSMENT_NODE, self._assessment_node)
        builder.add_node(_LEDGER_BOUNDARY_NODE, self._ledger_boundary_node)
        builder.add_node(_SYNTHESIS_NODE, self._synthesis_node)
        builder.add_node(_SYNTHESIS_BOUNDARY_NODE, self._synthesis_boundary_node)
        builder.add_node(_CITATION_NODE, self._citation_node)
        builder.add_node(_REPORT_BOUNDARY_NODE, self._report_boundary_node)
        builder.add_edge(START, _SCOPE_NODE)
        return builder.compile(checkpointer=checkpointer)

    async def _scope_node(self, state: ResearchState) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_SCOPE_NODE):
            return Command(goto=END)

        scope = await self.planning.scope(run_id)
        record_event(
            "research.scope.completed",
            component="research",
            workspace_id=state.get("workspace_id"),
            operation_id=run_id,
            attributes={
                "constraint_count": len(scope.constraints),
                "success_criteria_count": len(scope.success_criteria),
            },
        )
        return Command(
            update=ResearchState(
                goal=scope.goal,
                constraints=list(scope.constraints),
                success_criteria=list(scope.success_criteria),
            ),
            goto=_DECOMPOSE_NODE,
        )

    async def _decompose_node(self, state: ResearchState) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_DECOMPOSE_NODE):
            return Command(goto=END)

        scope = self._scope_from_state(run_id, state)
        decomposition, ids = await self.planning.decompose(run_id, scope=scope)
        record_event(
            "research.decomposition.completed",
            component="research",
            workspace_id=state.get("workspace_id"),
            operation_id=run_id,
            attributes={"sub_question_count": len(decomposition.sub_questions)},
        )
        return Command(
            update=ResearchState(sub_question_ids=ids),
            goto=_PLANNING_BOUNDARY_NODE,
        )

    async def _planning_boundary_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_PLANNING_BOUNDARY_NODE):
            return Command(goto=END)

        newly_completed = self._mark_planning_ready(run_id)
        if newly_completed:
            record_event(
                "research.planning.completed",
                component="research",
                workspace_id=state.get("workspace_id"),
                operation_id=run_id,
                attributes={"sub_question_count": len(state.get("sub_question_ids", []))},
            )
        # A deliberate durable boundary: the next worker claim resumes this exact checkpoint and
        # continues into retrieval without repeating persisted scope/decomposition work.
        interrupt({"type": "research_planning_ready", "run_id": run_id})
        return Command(goto=_RETRIEVE_NEXT_NODE)

    async def _retrieve_next_node(self, state: ResearchState) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_RETRIEVE_NEXT_NODE):
            return Command(goto=END)

        sub_question_id = self.retrieval.next_pending_sub_question_id(run_id)
        if sub_question_id is None:
            return Command(
                update=ResearchState(
                    current_sub_question_id=None,
                    evidence_ids=self.retrieval.evidence_ids_for_run(run_id),
                ),
                goto=_EVIDENCE_BOUNDARY_NODE,
            )

        result = await self.retrieval.retrieve_sub_question(
            run_id=run_id,
            sub_question_id=sub_question_id,
        )
        evidence_ids = list(state.get("evidence_ids", []))
        for evidence_id in result.evidence_ids:
            if evidence_id not in evidence_ids:
                evidence_ids.append(evidence_id)
        return Command(
            update=ResearchState(
                current_sub_question_id=None,
                evidence_ids=evidence_ids,
            ),
            goto=_RETRIEVE_NEXT_NODE,
        )

    async def _evidence_boundary_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_EVIDENCE_BOUNDARY_NODE):
            return Command(goto=END)

        newly_completed = self._mark_evidence_ready(run_id)
        if newly_completed:
            record_event(
                "research.evidence.completed",
                component="research",
                workspace_id=state.get("workspace_id"),
                operation_id=run_id,
                attributes={"evidence_count": len(state.get("evidence_ids", []))},
            )
        # A deliberate durable boundary before claim synthesis.
        interrupt({"type": "research_evidence_ready", "run_id": run_id})
        return Command(goto=_LEDGER_NODE)

    async def _ledger_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_LEDGER_NODE):
            return Command(goto=END)

        result = await self.ledger.build(run_id)
        return Command(
            update=ResearchState(claim_ids=list(result.claim_ids)),
            goto=_ASSESSMENT_NODE,
        )

    async def _assessment_node(self, state: ResearchState) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_ASSESSMENT_NODE):
            return Command(goto=END)
        pending = await self.assessment.assess(run_id)
        return Command(goto=_RETRIEVE_NEXT_NODE if pending else _LEDGER_BOUNDARY_NODE)

    async def _ledger_boundary_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_LEDGER_BOUNDARY_NODE):
            return Command(goto=END)

        newly_completed = self._mark_ledger_ready(run_id)
        if newly_completed:
            record_event(
                "research.ledger.ready",
                component="research",
                workspace_id=state.get("workspace_id"),
                operation_id=run_id,
                attributes={"claim_count": len(state.get("claim_ids", []))},
            )
        interrupt({"type": "research_ledger_ready", "run_id": run_id})
        if not self._report_requested(run_id):
            return Command(goto=END)
        return Command(goto=_SYNTHESIS_NODE)

    async def _synthesis_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_SYNTHESIS_NODE):
            return Command(goto=END)

        result = await self.synthesis.synthesize(run_id)
        return Command(
            update=ResearchState(report_id=result.report_id),
            goto=_SYNTHESIS_BOUNDARY_NODE,
        )

    async def _synthesis_boundary_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_SYNTHESIS_BOUNDARY_NODE):
            return Command(goto=END)

        newly_completed = self._mark_synthesis_ready(run_id)
        if newly_completed:
            record_event(
                "research.synthesis.ready",
                component="research",
                workspace_id=state.get("workspace_id"),
                operation_id=run_id,
                attributes={"report_id": state.get("report_id")},
            )
        interrupt({"type": "research_synthesis_ready", "run_id": run_id})
        return Command(goto=_CITATION_NODE)

    async def _citation_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_CITATION_NODE):
            return Command(goto=END)

        result = self.citations.validate(run_id)
        return Command(
            update=ResearchState(report_id=result.report_id),
            goto=_REPORT_BOUNDARY_NODE,
        )

    async def _report_boundary_node(
        self,
        state: ResearchState,
    ) -> ResearchState | Command[Any]:
        run_id = self._run_id(state)
        if not self._control_guard(run_id, node=_REPORT_BOUNDARY_NODE):
            return Command(goto=END)

        newly_completed = self._mark_report_ready(run_id)
        if newly_completed:
            record_event(
                "research.report.ready",
                component="research",
                workspace_id=state.get("workspace_id"),
                operation_id=run_id,
                attributes={"report_id": state.get("report_id")},
            )
        return Command(goto=END)

    def _control_guard(self, run_id: str, *, node: str) -> bool:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )

            now = utc_now()
            if run.cancel_requested:
                ResearchRunRepository(session).cancel_unfinished_children(run_id, now=now)
                run.status = "cancelled"
                run.current_step = "cancelled"
                run.completed_at = now
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                session.commit()
                return False

            if run.pause_requested:
                run.status = "paused"
                run.current_step = f"paused:{node}"
                run.lock_owner = None
                run.locked_at = None
                run.updated_at = now
                session.commit()
                interrupt({"type": "research_pause", "run_id": run_id, "node": node})

            run.status = "running"
            run.current_step = node
            run.updated_at = now
            session.commit()
            return True

    def _mark_planning_ready(self, run_id: str) -> bool:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            if run.planning_completed_at is not None:
                return False
            now = utc_now()
            run.planning_completed_at = now
            run.status = "pending"
            run.current_step = "planning.ready"
            run.lock_owner = None
            run.locked_at = None
            run.error_code = None
            run.updated_at = now
            session.commit()
            return True

    def _mark_evidence_ready(self, run_id: str) -> bool:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            if run.evidence_completed_at is not None:
                return False
            now = utc_now()
            run.evidence_completed_at = now
            run.status = "pending"
            run.current_step = "evidence.ready"
            run.lock_owner = None
            run.locked_at = None
            run.error_code = None
            run.updated_at = now
            session.commit()
            return True

    def _mark_ledger_ready(self, run_id: str) -> bool:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            if run.ledger_completed_at is not None:
                return False
            now = utc_now()
            run.ledger_completed_at = now
            run.status = "pending"
            run.current_step = "ledger.ready"
            run.lock_owner = None
            run.locked_at = None
            run.error_code = None
            run.updated_at = now
            session.commit()
            return True

    def _mark_synthesis_ready(self, run_id: str) -> bool:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            if run.synthesis_completed_at is not None:
                return False
            now = utc_now()
            run.synthesis_completed_at = now
            run.status = "pending"
            run.current_step = "synthesis.ready"
            run.lock_owner = None
            run.locked_at = None
            run.error_code = None
            run.updated_at = now
            session.commit()
            return True

    def _mark_report_ready(self, run_id: str) -> bool:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            if run.report_completed_at is not None:
                return False
            now = utc_now()
            run.report_completed_at = now
            run.status = "completed"
            run.current_step = "report.ready"
            run.completed_at = now
            run.lock_owner = None
            run.locked_at = None
            run.error_code = None
            run.updated_at = now
            session.commit()
            return True

    def _report_requested(self, run_id: str) -> bool:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            return run.report_requested

    def _scope_from_state(self, run_id: str, state: ResearchState) -> ResearchScopeOutput:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            # V2 checkpoints intentionally keep only the small legacy projection. The
            # persisted artifact also carries user facts, assumptions and unknowns.
            if run is not None and run.contract_version >= 2 and run.scope_json is not None:
                return ResearchScopeOutput.model_validate_json(run.scope_json)
            goal = state.get("goal")
            success_criteria = state.get("success_criteria")
            if (run is None or run.contract_version < 2) and goal and success_criteria:
                return ResearchScopeOutput(
                    goal=goal,
                    constraints=list(state.get("constraints", [])),
                    success_criteria=list(success_criteria),
                )
            if run is None or run.scope_json is None:
                raise ApiError(
                    code="RESEARCH_SCOPE_MISSING",
                    message="The research run has no persisted scope to decompose.",
                    status_code=409,
                )
            return ResearchScopeOutput.model_validate_json(run.scope_json)

    @staticmethod
    def _run_id(state: ResearchState) -> str:
        run_id = state.get("run_id")
        if not run_id:
            raise ApiError(
                code="RESEARCH_STATE_INVALID",
                message="The ResearchGraph state is missing its run identifier.",
                status_code=500,
            )
        return run_id

    def _require_graph(self) -> Any:
        if self._graph is None:
            raise RuntimeError("ResearchGraphRuntime.start() must be called before execution.")
        return self._graph

    def _require_checkpointer(self) -> AsyncSqliteSaver:
        if self._checkpointer is None:
            raise RuntimeError("ResearchGraphRuntime.start() must be called before checkpoint I/O.")
        return self._checkpointer

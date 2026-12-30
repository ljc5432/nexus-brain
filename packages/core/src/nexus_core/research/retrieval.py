from __future__ import annotations

import json
from dataclasses import dataclass
from typing import cast
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult

from nexus_core.errors import ApiError
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.observability import record_event
from nexus_core.research.budget import remaining_request_allowance
from nexus_core.research.evidence import ResearchEvidenceNormalizer
from nexus_core.research.repository import (
    ResearchEvidenceRepository,
    ResearchStepRepository,
    ResearchSubQuestionRepository,
)
from nexus_core.research.request_policy import retrieval_query_allowance
from nexus_core.retrieval.schemas import RetrievalRequest
from nexus_core.retrieval.service import (
    ModelGatewayQueryEmbedder,
    RetrievalService,
    physical_embedding_request_bound,
)
from nexus_core.retrieval.strong import StrongRetrievalService
from nexus_core.retrieval.strong_schemas import StrongRetrievalRequest
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
    utc_now,
)

RETRIEVAL_TOP_K = 5


@dataclass(frozen=True, slots=True)
class SubQuestionRetrievalResult:
    sub_question_id: str
    evidence_ids: list[str]
    hit_count: int
    created_count: int
    reused_count: int
    merged_count: int


class ResearchRetrievalCoordinator:
    """S5A-backed sub-question retrieval plus deterministic evidence normalization/dedup."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
        vector_index: VectorIndex | None,
    ) -> None:
        self.storage = storage
        self.model_runtime = model_runtime
        self.vector_index = vector_index

    def next_pending_sub_question_id(self, run_id: str) -> str | None:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            question = ResearchSubQuestionRepository(session).next_pending(run_id)
            return None if question is None else question.id

    def evidence_ids_for_run(self, run_id: str) -> list[str]:
        with self.storage.session() as session:
            return [item.id for item in ResearchEvidenceRepository(session).list_for_run(run_id)]

    async def retrieve_sub_question(
        self,
        *,
        run_id: str,
        sub_question_id: str,
    ) -> SubQuestionRetrievalResult:
        retrieval_query, workspace_id, step_id = self._begin_step(run_id, sub_question_id)
        try:
            with self.storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                question_for_policy = session.get(ResearchSubQuestionModel, sub_question_id)
                strong_trace = None
                if (
                    run is not None
                    and run.contract_version >= 2
                    and question_for_policy is not None
                ):
                    task_result = json.loads(question_for_policy.task_result_json or "{}")
                    supplemental = bool(task_result.get("pending_query"))
                    pending = len(
                        list(
                            session.scalars(
                                select(ResearchSubQuestionModel).where(
                                    ResearchSubQuestionModel.run_id == run_id,
                                    ResearchSubQuestionModel.status == "pending",
                                )
                            )
                        )
                    )
                    ceiling = 16 if supplemental else 14
                    query_request_cost = (
                        physical_embedding_request_bound(session, workspace_id)
                        if self.vector_index is not None
                        else 1
                    )
                    allowance = retrieval_query_allowance(
                        remaining_requests=remaining_request_allowance(session, run),
                        pending_tasks=pending,
                        query_allowance=max(0, ceiling - run.retrieval_query_count - pending),
                        supplemental=supplemental,
                        query_request_cost=query_request_cost,
                    )
                    if allowance < 1:
                        raise ApiError(
                            code="RESEARCH_BUDGET_QUERY_EXHAUSTED",
                            message="The research retrieval-query budget is exhausted.",
                            status_code=409,
                        )
                    document_ids = (
                        None
                        if run.allowed_document_ids_json is None
                        else json.loads(run.allowed_document_ids_json)
                    )
                    model_id = run.generation_model_id
                    session.commit()

                    async def before_query(query: str) -> None:
                        self._reserve_query(
                            run_id, sub_question_id, query, supplemental=supplemental
                        )

                    strong = await StrongRetrievalService(
                        session,
                        model_runtime=self.model_runtime,
                        vector_index=self.vector_index,
                        before_query=before_query,
                    ).retrieve(
                        StrongRetrievalRequest(
                            workspace_id=workspace_id,
                            query=retrieval_query,
                            generation_model_id=model_id,
                            document_ids=document_ids,
                            # Decomposition already produced a focused retrieval query. Reuse
                            # the task wording as a complementary query, without another LLM call.
                            rewrite=False,
                            queries=[] if supplemental else [question_for_policy.question[:4000]],
                            max_queries=allowance,
                            max_sources=12,
                            max_context_chars=18000,
                        )
                    )
                    response = strong.retrieval
                    strong_trace = strong.trace
                else:
                    response = await RetrievalService(
                        session,
                        embedder=ModelGatewayQueryEmbedder(session, self.model_runtime),
                        vector_index=self.vector_index,
                    ).retrieve(
                        RetrievalRequest(
                            workspace_id=workspace_id,
                            query=retrieval_query,
                            top_k=RETRIEVAL_TOP_K,
                        )
                    )

                ingest = ResearchEvidenceNormalizer(session).ingest_hits(
                    run_id=run_id,
                    sub_question_id=sub_question_id,
                    hits=response.hits,
                )
                question = ResearchSubQuestionRepository(session).get(sub_question_id)
                step = session.get(ResearchStepModel, step_id)
                if question is None or step is None:
                    raise ApiError(
                        code="RESEARCH_RETRIEVAL_STATE_MISSING",
                        message="The retrieval step disappeared before it could be persisted.",
                        status_code=409,
                    )

                now = utc_now()
                run = session.get(ResearchRunModel, run_id)
                if run is not None and run.contract_version >= 2 and ingest.created_count:
                    run.evidence_revision += 1
                task_result = json.loads(question.task_result_json or "{}")
                task_result.pop("pending_query", None)
                question.task_result_json = json.dumps(task_result, ensure_ascii=False)
                question.status = "completed"
                question.retrieval_trace_json = json.dumps(
                    {
                        "top_k": RETRIEVAL_TOP_K,
                        "retrieval_query": retrieval_query,
                        "hit_ids": [hit.chunk_id for hit in response.hits],
                        "evidence_ids": ingest.evidence_ids,
                        "trace": response.trace.model_dump(mode="json"),
                        "strong_retrieval": strong_trace,
                        "request_policy": (
                            {
                                "query_allowance": allowance,
                                "query_request_cost": query_request_cost,
                                "rewrite": "reuse_planned_task_queries",
                                "downstream_requests_reserved": True,
                            }
                            if strong_trace is not None
                            else None
                        ),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                question.updated_at = now
                step.status = "completed"
                step.completed_at = now
                step.error_code = None
                step.metadata_json = json.dumps(
                    {
                        "hit_count": len(response.hits),
                        "evidence_count": len(ingest.evidence_ids),
                        "created_count": ingest.created_count,
                        "reused_count": ingest.reused_count,
                        "merged_count": ingest.merged_count,
                    },
                    sort_keys=True,
                )
                session.commit()
        except ApiError as error:
            self._fail_step(run_id, sub_question_id, step_id, error.code)
            raise
        except Exception:
            self._fail_step(run_id, sub_question_id, step_id, "RESEARCH_RETRIEVAL_FAILED")
            raise

        record_event(
            "research.retrieval.completed",
            component="research",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={
                "sub_question_id": sub_question_id,
                "hit_count": len(response.hits),
                "evidence_count": len(ingest.evidence_ids),
                "dense_error_code": response.trace.dense_error_code,
            },
        )
        record_event(
            "research.evidence.normalized",
            component="research",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={
                "sub_question_id": sub_question_id,
                "created_count": ingest.created_count,
                "reused_count": ingest.reused_count,
            },
        )
        record_event(
            "research.evidence.deduplicated",
            component="research",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={
                "sub_question_id": sub_question_id,
                "merged_count": ingest.merged_count,
                "canonical_evidence_count": len(ingest.evidence_ids),
            },
        )
        return SubQuestionRetrievalResult(
            sub_question_id=sub_question_id,
            evidence_ids=ingest.evidence_ids,
            hit_count=len(response.hits),
            created_count=ingest.created_count,
            reused_count=ingest.reused_count,
            merged_count=ingest.merged_count,
        )

    def completed_result(self, sub_question_id: str) -> SubQuestionRetrievalResult | None:
        with self.storage.session() as session:
            question = ResearchSubQuestionRepository(session).get(sub_question_id)
            if question is None or question.status != "completed":
                return None
            links = ResearchEvidenceRepository(session).links_for_sub_question(sub_question_id)
            return SubQuestionRetrievalResult(
                sub_question_id=sub_question_id,
                evidence_ids=[link.evidence_id for link in links],
                hit_count=len(links),
                created_count=0,
                reused_count=len(links),
                merged_count=0,
            )

    def _begin_step(self, run_id: str, sub_question_id: str) -> tuple[str, str, str]:
        with self.storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            question_repo = ResearchSubQuestionRepository(session)
            question = question_repo.get(sub_question_id)
            if run is None:
                raise ApiError(
                    code="RESEARCH_RUN_NOT_FOUND",
                    message="The research run no longer exists.",
                    status_code=404,
                )
            if question is None or question.run_id != run_id:
                raise ApiError(
                    code="RESEARCH_SUBQUESTION_NOT_FOUND",
                    message="The research sub-question does not belong to this run.",
                    status_code=404,
                )
            if question.status == "completed":
                raise ApiError(
                    code="RESEARCH_SUBQUESTION_ALREADY_COMPLETED",
                    message="The research sub-question is already complete.",
                    status_code=409,
                )

            steps = ResearchStepRepository(session)
            step_key = f"retrieve:{question.id}"
            now = utc_now()
            step = ResearchStepModel(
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
            question.status = "running"
            question.updated_at = now
            run.current_step = step_key
            run.updated_at = now
            session.commit()
            task_result = json.loads(question.task_result_json or "{}")
            query = (
                task_result.get("pending_query") or question.retrieval_query or question.question
            )
            return query, run.workspace_id, step.id

    def _reserve_query(
        self, run_id: str, question_id: str, query: str, *, supplemental: bool
    ) -> None:
        """Reserve each actual retrieval before I/O; restart never refunds this counter."""
        with self.storage.session() as session:
            ceiling = 16 if supplemental else 14
            result = session.execute(
                update(ResearchRunModel)
                .where(
                    ResearchRunModel.id == run_id,
                    ResearchRunModel.retrieval_query_count < ceiling,
                    ResearchRunModel.cancel_requested.is_(False),
                    ResearchRunModel.pause_requested.is_(False),
                )
                .values(retrieval_query_count=ResearchRunModel.retrieval_query_count + 1)
            )
            if cast(CursorResult[object], result).rowcount != 1:
                session.rollback()
                raise ApiError(
                    code="RESEARCH_BUDGET_QUERY_EXHAUSTED",
                    message="No research query allowance remains or control was requested.",
                    status_code=409,
                )
            question = session.get(ResearchSubQuestionModel, question_id)
            if question is not None:
                history = json.loads(question.query_history_json or "[]")
                history.append(query)
                question.query_history_json = json.dumps(history, ensure_ascii=False)
            session.commit()

    def _fail_step(
        self,
        run_id: str,
        sub_question_id: str,
        step_id: str,
        error_code: str,
    ) -> None:
        with self.storage.session() as session:
            question = ResearchSubQuestionRepository(session).get(sub_question_id)
            step = session.get(ResearchStepModel, step_id)
            now = utc_now()
            if question is not None and question.run_id == run_id:
                question.status = "failed"
                question.updated_at = now
            if step is not None and step.run_id == run_id:
                step.status = "failed"
                step.completed_at = now
                step.error_code = error_code
            session.commit()

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import uuid4

from nexus_core.errors import ApiError
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway import ModelGatewayRuntime
from nexus_core.observability import record_event
from nexus_core.research.evidence import ResearchEvidenceNormalizer
from nexus_core.research.repository import (
    ResearchEvidenceRepository,
    ResearchStepRepository,
    ResearchSubQuestionRepository,
)
from nexus_core.retrieval.schemas import RetrievalRequest
from nexus_core.retrieval.service import ModelGatewayQueryEmbedder, RetrievalService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ResearchRunModel, ResearchStepModel, utc_now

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
                question.status = "completed"
                question.retrieval_trace_json = json.dumps(
                    {
                        "top_k": RETRIEVAL_TOP_K,
                        "retrieval_query": retrieval_query,
                        "hit_ids": [hit.chunk_id for hit in response.hits],
                        "evidence_ids": ingest.evidence_ids,
                        "trace": response.trace.model_dump(mode="json"),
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
            return question.retrieval_query or question.question, run.workspace_id, step.id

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

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.model_gateway import ModelGatewayRuntime, ModelService
from nexus_core.model_gateway.request_guard import is_request_guard_stop
from nexus_core.observability import record_event
from nexus_core.research.calculations import check_calculation, inline_checks
from nexus_core.research.ledger_context import build_ledger_context, evidence_metadata
from nexus_core.research.prompts import build_evidence_ledger_prompt
from nexus_core.research.repository import (
    ResearchClaimRepository,
    ResearchEvidenceRepository,
    ResearchStepRepository,
    ResearchSubQuestionRepository,
)
from nexus_core.research.schemas import (
    ResearchLedgerClaimDraft,
    ResearchLedgerOutput,
)
from nexus_core.research.versions import invalidate_derived_artifacts
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ModelProfileModel,
    ModelSettingsModel,
    ResearchClaimEvidenceModel,
    ResearchClaimModel,
    ResearchEvidenceLinkModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
    utc_now,
)

LEDGER_STEP_KEY = "build_evidence_ledger"
MAX_LEDGER_EVIDENCE_ITEMS = 24
MAX_LEDGER_EXCERPT_CHARS = 4000
MAX_LEDGER_TOTAL_EXCERPT_CHARS = 36_000
MAX_LEDGER_EVIDENCE_PER_SUBQUESTION = 3


def _ledger_prompt(
    *, query: str, sub_questions: list[dict[str, Any]], evidence: list[dict[str, Any]]
) -> str:
    prompt = build_evidence_ledger_prompt(
        query=query, sub_questions=sub_questions, evidence=evidence
    )
    if any(item.get("criterion_ids") for item in sub_questions):
        prompt += (
            "\nFor every derived numerical calculation, populate the claim's calculations "
            "with a numeric expression, expected_value and unit. Use only numbers, "
            "parentheses and + - * /. Preserve the given conditions and denominators. "
            "Do not treat a correct computation as proof of a method's empirical benefit."
        )
    return prompt


@dataclass(frozen=True, slots=True)
class ResearchLedgerResult:
    claim_ids: list[str]
    claim_count: int
    support_link_count: int
    conflict_link_count: int


class ResearchLedgerCoordinator:
    """Build and persist a validated Claim -> Evidence ledger for one research run."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
    ) -> None:
        self.storage = storage
        self.model_runtime = model_runtime

    async def build(self, run_id: str) -> ResearchLedgerResult:
        existing = self._load_existing(run_id)
        if existing is not None:
            return existing

        query, model_id, step_id, evidence_payload, sub_questions = self._begin_step(run_id)
        if not evidence_payload:
            output = ResearchLedgerOutput(
                claims=[
                    ResearchLedgerClaimDraft(
                        claim=(
                            "No workspace evidence was retrieved for this research run, so no "
                            "evidence-backed conclusion can be established."
                        ),
                        classification="insufficient_evidence",
                        supporting_evidence_ids=[],
                        conflicting_evidence_ids=[],
                    )
                ]
            )
            return self._persist(
                run_id,
                step_id,
                output,
                evidence_ids=set(),
                fallback_reason="NO_WORKSPACE_EVIDENCE",
            )

        fallback_reason: str | None = None
        try:
            with self.storage.session() as session:
                result = await ModelService(session, self.model_runtime).generate_structured(
                    model_id=model_id,
                    input_text=_ledger_prompt(
                        query=query,
                        sub_questions=sub_questions,
                        evidence=evidence_payload,
                    ),
                    response_model=ResearchLedgerOutput,
                    max_output_tokens=8192,
                    temperature=0.0,
                    schema_name="research_evidence_ledger",
                )
            output = result.output
        except ApiError as error:
            with self.storage.session() as session:
                run = self._require_run(session, run_id)
                upgraded = run.contract_version >= 2
            if not upgraded or is_request_guard_stop(error.code):
                self._fail_step(run_id, step_id, error.code)
                raise
            fallback_reason = error.code
            output = ResearchLedgerOutput(
                claims=[
                    ResearchLedgerClaimDraft(
                        claim="研究取证或模型处理未完成, 当前无法形成经过支持检查的结论。",
                        classification="insufficient_evidence",
                    )
                ]
            )

        try:
            return self._persist(
                run_id,
                step_id,
                output,
                evidence_ids={item["evidence_id"] for item in evidence_payload},
                fallback_reason=fallback_reason,
            )
        except ApiError as error:
            self._fail_step(run_id, step_id, error.code)
            raise

    def _load_existing(self, run_id: str) -> ResearchLedgerResult | None:
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if (
                run.contract_version >= 2
                and run.ledger_revision is not None
                and run.ledger_revision != run.evidence_revision
            ):
                invalidate_derived_artifacts(session, run)
                session.commit()
            claims = ResearchClaimRepository(session).list_for_run(run_id)
            if not claims:
                return None
            links = ResearchClaimRepository(session).evidence_for_claims(
                [claim.id for claim in claims]
            )
            support_count = sum(link.relation == "support" for link in links)
            conflict_count = sum(link.relation == "conflict" for link in links)
            return ResearchLedgerResult(
                claim_ids=[claim.id for claim in claims],
                claim_count=len(claims),
                support_link_count=support_count,
                conflict_link_count=conflict_count,
            )

    def _begin_step(
        self,
        run_id: str,
    ) -> tuple[str, str, str, list[dict[str, Any]], list[dict[str, Any]]]:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if run.evidence_completed_at is None:
                raise ApiError(
                    code="RESEARCH_EVIDENCE_NOT_READY",
                    message="The research evidence stage must complete before ledger synthesis.",
                    status_code=409,
                )

            model_id = self._resolve_model_id(session, run)
            evidence_repo = ResearchEvidenceRepository(session)
            all_evidence = evidence_repo.list_for_run(run_id)
            links = evidence_repo.links_for_run(run_id)
            questions = ResearchSubQuestionRepository(session).list_for_run(run_id)
            primary_evidence = [
                item
                for item in all_evidence
                if not evidence_metadata(item).get("ledger_context_only")
            ]
            selected_ids = self._select_evidence_ids(
                questions=questions,
                links=links,
                all_evidence_ids=[item.id for item in primary_evidence],
                document_ids_by_evidence_id={
                    item.id: item.document_id for item in primary_evidence
                },
            )
            by_id = {item.id: item for item in all_evidence}
            context = build_ledger_context(
                session,
                run=run,
                seeds=[by_id[evidence_id] for evidence_id in selected_ids],
                links=links,
                max_items=MAX_LEDGER_EVIDENCE_ITEMS,
                max_excerpt_chars=MAX_LEDGER_EXCERPT_CHARS,
                max_total_chars=MAX_LEDGER_TOTAL_EXCERPT_CHARS,
            )
            evidence_payload = context.evidence
            if run.contract_version >= 2 and len(evidence_repo.list_for_run(run_id)) > len(
                all_evidence
            ):
                run.evidence_revision += 1
            sub_questions = [
                {
                    "sub_question_id": question.id,
                    "criterion_ids": json.loads(question.criterion_ids_json or "[]"),
                    "ordinal": question.ordinal,
                    "question": question.question,
                    "purpose": question.purpose,
                }
                for question in questions
            ]

            steps = ResearchStepRepository(session)
            step = ResearchStepModel(
                id=str(uuid4()),
                run_id=run_id,
                step_key=LEDGER_STEP_KEY,
                status="running",
                attempt_no=steps.next_attempt_no(run_id, LEDGER_STEP_KEY),
                started_at=now,
                completed_at=None,
                error_code=None,
                metadata_json=json.dumps(
                    {
                        "context": context.metadata,
                        "input_hash": hashlib.sha256(
                            _ledger_prompt(
                                query=run.query,
                                sub_questions=sub_questions,
                                evidence=evidence_payload,
                            ).encode("utf-8")
                        ).hexdigest(),
                    },
                    sort_keys=True,
                ),
            )
            steps.add(step)
            run.current_step = LEDGER_STEP_KEY
            run.updated_at = now
            session.commit()
            return run.query, model_id, step.id, evidence_payload, sub_questions

    def _persist(
        self,
        run_id: str,
        step_id: str,
        output: ResearchLedgerOutput,
        *,
        evidence_ids: set[str],
        fallback_reason: str | None,
    ) -> ResearchLedgerResult:
        self._validate_references(output, evidence_ids=evidence_ids)
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            step = session.get(ResearchStepModel, step_id)
            if step is None:
                raise ApiError(
                    code="RESEARCH_LEDGER_STATE_MISSING",
                    message="The research ledger step disappeared before persistence.",
                    status_code=409,
                )

            repo = ResearchClaimRepository(session)
            if repo.list_for_run(run_id):
                raise ApiError(
                    code="RESEARCH_LEDGER_ALREADY_EXISTS",
                    message="The research run already has a persisted evidence ledger.",
                    status_code=409,
                )

            claims: list[ResearchClaimModel] = []
            links: list[ResearchClaimEvidenceModel] = []
            calculation_checks: list[dict[str, Any]] = []
            for ordinal, draft in enumerate(output.claims, start=1):
                if run.contract_version >= 2:
                    checks = [
                        check_calculation(item.expression, item.expected_value)
                        for item in draft.calculations
                    ] + inline_checks(draft.claim)
                    calculation_checks.extend({"claim_ordinal": ordinal, **item} for item in checks)
                    if any(not item["valid"] for item in checks):
                        draft.classification = "insufficient_evidence"
                        draft.claim = ("数值校验未通过, 暂不能确认以下事项: " + draft.claim)[:4000]
                claim_id = str(uuid4())
                claims.append(
                    ResearchClaimModel(
                        id=claim_id,
                        run_id=run_id,
                        ordinal=ordinal,
                        claim=draft.claim.strip(),
                        classification=draft.classification,
                        created_at=now,
                    )
                )
                links.extend(
                    ResearchClaimEvidenceModel(
                        id=str(uuid4()),
                        claim_id=claim_id,
                        evidence_id=evidence_id,
                        relation="support",
                    )
                    for evidence_id in draft.supporting_evidence_ids
                )
                links.extend(
                    ResearchClaimEvidenceModel(
                        id=str(uuid4()),
                        claim_id=claim_id,
                        evidence_id=evidence_id,
                        relation="conflict",
                    )
                    for evidence_id in draft.conflicting_evidence_ids
                )

            repo.add_all(claims, links)
            step.status = "completed"
            step.completed_at = now
            step.error_code = None
            step_metadata = json.loads(step.metadata_json or "{}")
            step.metadata_json = json.dumps(
                {
                    **step_metadata,
                    "calculation_checks": calculation_checks,
                    "claim_count": len(claims),
                    "evidence_backed_count": sum(
                        claim.classification == "evidence_backed" for claim in claims
                    ),
                    "inference_count": sum(claim.classification == "inference" for claim in claims),
                    "insufficient_evidence_count": sum(
                        claim.classification == "insufficient_evidence" for claim in claims
                    ),
                    "support_link_count": sum(link.relation == "support" for link in links),
                    "conflict_link_count": sum(link.relation == "conflict" for link in links),
                    "fallback_reason": fallback_reason,
                    "fallback": fallback_reason is not None,
                    "reason": fallback_reason,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            run.current_step = "ledger.completed"
            if run.contract_version >= 2:
                run.ledger_revision = run.evidence_revision
            run.updated_at = now
            run.error_code = None
            workspace_id = run.workspace_id
            session.commit()

        result = ResearchLedgerResult(
            claim_ids=[claim.id for claim in claims],
            claim_count=len(claims),
            support_link_count=sum(link.relation == "support" for link in links),
            conflict_link_count=sum(link.relation == "conflict" for link in links),
        )
        record_event(
            "research.ledger.completed",
            component="research",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={
                "claim_count": result.claim_count,
                "support_link_count": result.support_link_count,
                "conflict_link_count": result.conflict_link_count,
                "fallback_reason": fallback_reason,
            },
        )
        return result

    @staticmethod
    def _validate_references(
        output: ResearchLedgerOutput,
        *,
        evidence_ids: set[str],
    ) -> None:
        for draft in output.claims:
            referenced = set(draft.supporting_evidence_ids) | set(draft.conflicting_evidence_ids)
            unknown = referenced - evidence_ids
            if unknown:
                raise ApiError(
                    code="RESEARCH_LEDGER_INVALID_EVIDENCE_REFERENCE",
                    message=(
                        "The research ledger referenced evidence that does not belong to this run."
                    ),
                    status_code=409,
                    details={"invalid_reference_count": len(unknown)},
                )

    @staticmethod
    def _select_evidence_ids(
        *,
        questions: list[ResearchSubQuestionModel],
        links: list[ResearchEvidenceLinkModel],
        all_evidence_ids: list[str],
        document_ids_by_evidence_id: dict[str, str] | None = None,
    ) -> list[str]:
        question_ids = [question.id for question in questions]
        allowed_ids = set(all_evidence_ids)
        links_by_question: dict[str, list[ResearchEvidenceLinkModel]] = {
            question_id: [] for question_id in question_ids
        }
        for link in links:
            if link.sub_question_id in links_by_question and link.evidence_id in allowed_ids:
                links_by_question[link.sub_question_id].append(link)

        selected: list[str] = []
        ranked_by_question = {
            question_id: sorted(
                links_by_question[question_id],
                key=lambda link: (link.final_rank or 1_000_000, link.evidence_id),
            )[:MAX_LEDGER_EVIDENCE_PER_SUBQUESTION]
            for question_id in question_ids
        }
        for rank in range(MAX_LEDGER_EVIDENCE_PER_SUBQUESTION):
            for question_id in question_ids:
                ranked = ranked_by_question[question_id]
                if rank >= len(ranked):
                    continue
                link = ranked[rank]
                if link.evidence_id not in selected:
                    selected.append(link.evidence_id)

        coverage: dict[str, tuple[int, int]] = {}
        for evidence_id in all_evidence_ids:
            evidence_links = [link for link in links if link.evidence_id == evidence_id]
            best_rank = min(
                (link.final_rank or 1_000_000 for link in evidence_links),
                default=1_000_000,
            )
            coverage[evidence_id] = (len(evidence_links), best_rank)

        remaining = sorted(
            (evidence_id for evidence_id in all_evidence_ids if evidence_id not in selected),
            key=lambda evidence_id: (
                -coverage[evidence_id][0],
                coverage[evidence_id][1],
                evidence_id,
            ),
        )
        selected.extend(remaining)
        if document_ids_by_evidence_id:
            representatives: list[str] = []
            represented_documents: set[str] = set()
            for evidence_id in selected:
                document_id = document_ids_by_evidence_id[evidence_id]
                if document_id not in represented_documents:
                    representatives.append(evidence_id)
                    represented_documents.add(document_id)
            selected = representatives + [
                evidence_id for evidence_id in selected if evidence_id not in representatives
            ]
        return selected[:MAX_LEDGER_EVIDENCE_ITEMS]

    def _fail_step(self, run_id: str, step_id: str, error_code: str) -> None:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            step = session.get(ResearchStepModel, step_id)
            if step is not None:
                step.status = "failed"
                step.completed_at = now
                step.error_code = error_code
            run.error_code = error_code
            run.updated_at = now
            session.commit()

    @staticmethod
    def _resolve_model_id(session: Session, run: ResearchRunModel) -> str:
        model_id = run.generation_model_id
        if model_id is None:
            settings = session.get(ModelSettingsModel, 1)
            model_id = None if settings is None else settings.default_generation_model_id
        if model_id is None:
            raise ApiError(
                code="MODEL_DEFAULT_NOT_CONFIGURED",
                message="No default generation model is configured for research ledger synthesis.",
                status_code=409,
            )
        model = session.get(ModelProfileModel, model_id)
        if model is None or not model.enabled:
            raise ApiError(
                code="MODEL_NOT_FOUND",
                message="The research generation model does not exist or is disabled.",
                status_code=404,
            )
        if not model.can_generate or not model.can_structured_output:
            raise ApiError(
                code="MODEL_STRUCTURED_OUTPUT_UNSUPPORTED",
                message="The research generation model does not support structured output.",
                status_code=409,
            )
        return model_id

    @staticmethod
    def _require_run(session: Session, run_id: str) -> ResearchRunModel:
        run = session.get(ResearchRunModel, run_id)
        if run is None:
            raise ApiError(
                code="RESEARCH_RUN_NOT_FOUND",
                message="The research run does not exist.",
                status_code=404,
            )
        return run

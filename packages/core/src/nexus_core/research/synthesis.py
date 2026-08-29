from __future__ import annotations

import json
import re
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.model_gateway import ModelGatewayRuntime, ModelService
from nexus_core.observability import record_event
from nexus_core.research.prompts import build_research_synthesis_prompt
from nexus_core.research.repository import (
    ResearchClaimRepository,
    ResearchReportRepository,
    ResearchStepRepository,
)
from nexus_core.research.schemas import ResearchReportDraftOutput
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ModelProfileModel,
    ModelSettingsModel,
    ResearchClaimModel,
    ResearchReportModel,
    ResearchRunModel,
    ResearchStepModel,
    utc_now,
)

SYNTHESIS_STEP_KEY = "synthesize_research_report"
_SOURCE_MARKER_RE = re.compile(r"\[S\d+\]")
MAX_SYNTHESIS_CLAIM_CHARS = 3000


@dataclass(frozen=True, slots=True)
class ResearchSynthesisResult:
    report_id: str
    finding_count: int
    claim_count: int


class ResearchSynthesisCoordinator:
    """Synthesize the validated claim ledger into a durable report draft."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        model_runtime: ModelGatewayRuntime,
    ) -> None:
        self.storage = storage
        self.model_runtime = model_runtime

    async def synthesize(self, run_id: str) -> ResearchSynthesisResult:
        existing = self._load_existing(run_id)
        if existing is not None:
            return existing

        query, scope_json, model_id, step_id, claim_payload = self._begin_step(run_id)
        try:
            with self.storage.session() as session:
                result = await ModelService(session, self.model_runtime).generate_structured(
                    model_id=model_id,
                    input_text=build_research_synthesis_prompt(
                        query=query,
                        scope_json=scope_json,
                        claims=claim_payload,
                    ),
                    response_model=ResearchReportDraftOutput,
                    max_output_tokens=8192,
                    temperature=0.0,
                    schema_name="research_report_synthesis",
                )
            output = result.output
        except ApiError as error:
            self._fail_step(run_id, step_id, error.code)
            raise

        try:
            return self._persist(run_id, step_id, output)
        except ApiError as error:
            self._fail_step(run_id, step_id, error.code)
            raise

    def _load_existing(self, run_id: str) -> ResearchSynthesisResult | None:
        with self.storage.session() as session:
            self._require_run(session, run_id)
            report = ResearchReportRepository(session).get_for_run(run_id)
            if report is None:
                return None
            payload = self._decode_draft_payload(report.findings_json)
            findings = payload.get("findings", [])
            claims = ResearchClaimRepository(session).list_for_run(run_id)
            return ResearchSynthesisResult(
                report_id=report.id,
                finding_count=len(findings) if isinstance(findings, list) else 0,
                claim_count=len(claims),
            )

    def _begin_step(
        self,
        run_id: str,
    ) -> tuple[str, str | None, str, str, list[dict[str, object]]]:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if run.ledger_completed_at is None:
                raise ApiError(
                    code="RESEARCH_LEDGER_NOT_READY",
                    message="The evidence ledger must complete before report synthesis.",
                    status_code=409,
                )
            claims_repo = ResearchClaimRepository(session)
            claims = claims_repo.list_for_run(run_id)
            if not claims:
                raise ApiError(
                    code="RESEARCH_LEDGER_MISSING",
                    message="The research run has no persisted claim ledger to synthesize.",
                    status_code=409,
                )
            links = claims_repo.evidence_for_claims([claim.id for claim in claims])
            links_by_claim: dict[str, dict[str, list[str]]] = {
                claim.id: {"support": [], "conflict": []} for claim in claims
            }
            for link in links:
                bucket = links_by_claim.get(link.claim_id)
                if bucket is not None:
                    bucket[link.relation].append(link.evidence_id)

            claim_payload: list[dict[str, object]] = []
            for claim in claims:
                relations = links_by_claim[claim.id]
                claim_payload.append(
                    {
                        "claim_id": claim.id,
                        "ordinal": claim.ordinal,
                        "classification": claim.classification,
                        "claim": claim.claim[:MAX_SYNTHESIS_CLAIM_CHARS],
                        "supporting_evidence_ids": relations["support"],
                        "conflicting_evidence_ids": relations["conflict"],
                    }
                )

            model_id = self._resolve_model_id(session, run)
            steps = ResearchStepRepository(session)
            step = ResearchStepModel(
                id=str(uuid4()),
                run_id=run_id,
                step_key=SYNTHESIS_STEP_KEY,
                status="running",
                attempt_no=steps.next_attempt_no(run_id, SYNTHESIS_STEP_KEY),
                started_at=now,
                completed_at=None,
                error_code=None,
                metadata_json=None,
            )
            steps.add(step)
            run.current_step = SYNTHESIS_STEP_KEY
            run.updated_at = now
            run.error_code = None
            session.commit()
            return run.query, run.scope_json, model_id, step.id, claim_payload

    def _persist(
        self,
        run_id: str,
        step_id: str,
        output: ResearchReportDraftOutput,
    ) -> ResearchSynthesisResult:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            step = session.get(ResearchStepModel, step_id)
            if step is None:
                raise ApiError(
                    code="RESEARCH_SYNTHESIS_STATE_MISSING",
                    message="The research synthesis step disappeared before persistence.",
                    status_code=409,
                )

            claim_repo = ResearchClaimRepository(session)
            claims = claim_repo.list_for_run(run_id)
            claim_by_id = {claim.id: claim for claim in claims}
            claim_relations = claim_repo.evidence_for_claims(list(claim_by_id))
            conflicted_claim_ids = {
                relation.claim_id for relation in claim_relations if relation.relation == "conflict"
            }
            self._validate_claim_references(
                output,
                claim_by_id=claim_by_id,
                conflicted_claim_ids=conflicted_claim_ids,
            )
            self._reject_model_citation_markers(output)

            reports = ResearchReportRepository(session)
            if reports.get_for_run(run_id) is not None:
                raise ApiError(
                    code="RESEARCH_REPORT_ALREADY_EXISTS",
                    message="The research run already has a persisted report draft.",
                    status_code=409,
                )

            report = ResearchReportModel(
                id=str(uuid4()),
                run_id=run_id,
                executive_summary=output.executive_summary.strip(),
                findings_json=self._encode_draft_payload(output),
                conflicts_uncertainty=output.conflicts_uncertainty.strip(),
                conclusion=output.conclusion.strip(),
                report_markdown="",
                citation_validation_json=None,
                created_at=now,
                updated_at=now,
            )
            reports.add(report)
            step.status = "completed"
            step.completed_at = now
            step.error_code = None
            step.metadata_json = json.dumps(
                {
                    "claim_count": len(claims),
                    "finding_count": len(output.findings),
                    "inference_claim_count": sum(
                        claim.classification == "inference" for claim in claims
                    ),
                    "insufficient_evidence_claim_count": sum(
                        claim.classification == "insufficient_evidence" for claim in claims
                    ),
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            run.current_step = "synthesis.completed"
            run.updated_at = now
            run.error_code = None
            workspace_id = run.workspace_id
            session.commit()

        result = ResearchSynthesisResult(
            report_id=report.id,
            finding_count=len(output.findings),
            claim_count=len(claims),
        )
        record_event(
            "research.synthesis.completed",
            component="research",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={
                "report_id": report.id,
                "finding_count": result.finding_count,
                "claim_count": result.claim_count,
            },
        )
        return result

    @staticmethod
    def _validate_claim_references(
        output: ResearchReportDraftOutput,
        *,
        claim_by_id: dict[str, ResearchClaimModel],
        conflicted_claim_ids: set[str],
    ) -> None:
        allowed = set(claim_by_id)
        referenced: set[str] = set(output.executive_summary_claim_ids)
        referenced.update(output.conflicts_uncertainty_claim_ids)
        referenced.update(output.conclusion_claim_ids)
        finding_claim_ids: list[str] = []
        for finding in output.findings:
            finding_claim_ids.extend(finding.claim_ids)
            referenced.update(finding.claim_ids)

        unknown = referenced - allowed
        if unknown:
            raise ApiError(
                code="RESEARCH_REPORT_INVALID_CLAIM_REFERENCE",
                message="The report draft referenced claims that do not belong to this run.",
                status_code=409,
                details={"invalid_reference_count": len(unknown)},
            )
        if len(finding_claim_ids) != len(set(finding_claim_ids)):
            raise ApiError(
                code="RESEARCH_REPORT_DUPLICATE_FINDING_CLAIM",
                message="A research claim may appear in only one primary finding.",
                status_code=409,
            )

        classification_by_id = {
            claim_id: claim.classification for claim_id, claim in claim_by_id.items()
        }
        insufficient = {
            claim_id
            for claim_id, classification in classification_by_id.items()
            if classification == "insufficient_evidence"
        }
        finding_ids = set(finding_claim_ids)
        if insufficient & finding_ids:
            raise ApiError(
                code="RESEARCH_REPORT_INSUFFICIENT_AS_FINDING",
                message=(
                    "Insufficient-evidence claims must remain in the conflicts/uncertainty section."
                ),
                status_code=409,
            )
        uncertainty_ids = set(output.conflicts_uncertainty_claim_ids)
        missing_insufficient = insufficient - uncertainty_ids
        if missing_insufficient:
            raise ApiError(
                code="RESEARCH_REPORT_UNCERTAINTY_COVERAGE_MISSING",
                message="The report omitted insufficient-evidence claims from uncertainty.",
                status_code=409,
                details={"missing_claim_count": len(missing_insufficient)},
            )

        missing_conflicts = conflicted_claim_ids - uncertainty_ids
        if missing_conflicts:
            raise ApiError(
                code="RESEARCH_REPORT_CONFLICT_COVERAGE_MISSING",
                message="The report omitted conflicted claims from conflicts/uncertainty.",
                status_code=409,
                details={"missing_claim_count": len(missing_conflicts)},
            )

        required_findings = allowed - insufficient
        missing_findings = required_findings - finding_ids
        if missing_findings:
            raise ApiError(
                code="RESEARCH_REPORT_FINDING_COVERAGE_MISSING",
                message="The report omitted validated ledger claims from its primary findings.",
                status_code=409,
                details={"missing_claim_count": len(missing_findings)},
            )

    @staticmethod
    def _reject_model_citation_markers(output: ResearchReportDraftOutput) -> None:
        texts = [
            output.executive_summary,
            output.conflicts_uncertainty,
            output.conclusion,
            *(finding.title for finding in output.findings),
            *(finding.synthesis for finding in output.findings),
        ]
        if any(_SOURCE_MARKER_RE.search(text) for text in texts):
            raise ApiError(
                code="RESEARCH_REPORT_MODEL_CITATION_MARKER",
                message=(
                    "The synthesis model emitted citation markers reserved for deterministic "
                    "Workspace citation validation."
                ),
                status_code=409,
            )

    @staticmethod
    def _encode_draft_payload(output: ResearchReportDraftOutput) -> str:
        payload = {
            "schema_version": "research-report-draft-v1",
            "executive_summary_claim_ids": output.executive_summary_claim_ids,
            "findings": [finding.model_dump() for finding in output.findings],
            "conflicts_uncertainty_claim_ids": output.conflicts_uncertainty_claim_ids,
            "conclusion_claim_ids": output.conclusion_claim_ids,
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _decode_draft_payload(findings_json: str) -> dict[str, object]:
        try:
            payload = json.loads(findings_json)
        except json.JSONDecodeError as error:
            raise ApiError(
                code="RESEARCH_REPORT_DRAFT_INVALID",
                message="The persisted research report draft is invalid JSON.",
                status_code=409,
            ) from error
        if not isinstance(payload, dict):
            raise ApiError(
                code="RESEARCH_REPORT_DRAFT_INVALID",
                message="The persisted research report draft has an invalid shape.",
                status_code=409,
            )
        return payload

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
                message="No default generation model is configured for research synthesis.",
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

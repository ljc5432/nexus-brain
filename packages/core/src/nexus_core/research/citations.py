from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.orm import Session

from nexus_core.assistant.citations import CitationSource, validate_answer_citations
from nexus_core.errors import ApiError
from nexus_core.knowledge.repository import DocumentChunkRepository, DocumentRepository
from nexus_core.observability import record_event
from nexus_core.research.evidence import evidence_fingerprint
from nexus_core.research.repository import (
    ResearchClaimRepository,
    ResearchEvidenceRepository,
    ResearchReportRepository,
    ResearchStepRepository,
)
from nexus_core.research.schemas import ResearchReportDraftOutput
from nexus_core.research.synthesis import (
    REPORT_CLAIM_CONTRACT_VERSION,
    ResearchSynthesisCoordinator,
)
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ResearchClaimModel,
    ResearchEvidenceItemModel,
    ResearchReportModel,
    ResearchRunModel,
    ResearchStepModel,
    utc_now,
)

CITATION_VALIDATION_STEP_KEY = "validate_research_citations"


@dataclass(frozen=True, slots=True)
class ResearchCitationValidationResult:
    report_id: str
    source_count: int
    cited_claim_count: int


class ResearchCitationValidator:
    """Validate ResearchReport provenance and render deterministic Workspace citations."""

    def __init__(self, *, storage: StorageRuntime) -> None:
        self.storage = storage

    def validate(self, run_id: str) -> ResearchCitationValidationResult:
        existing = self._load_validated(run_id)
        if existing is not None:
            return existing

        step_id = self._begin_step(run_id)
        try:
            return self._validate_and_persist(run_id, step_id)
        except ApiError as error:
            self._fail_step(run_id, step_id, error.code)
            raise

    def _load_validated(self, run_id: str) -> ResearchCitationValidationResult | None:
        with self.storage.session() as session:
            self._require_run(session, run_id)
            report = ResearchReportRepository(session).get_for_run(run_id)
            if report is None or report.citation_validation_json is None:
                return None
            try:
                payload = json.loads(report.citation_validation_json)
            except json.JSONDecodeError:
                return None
            sources = payload.get("sources", []) if isinstance(payload, dict) else []
            cited_claim_count = (
                int(payload.get("cited_claim_count", 0)) if isinstance(payload, dict) else 0
            )
            return ResearchCitationValidationResult(
                report_id=report.id,
                source_count=len(sources) if isinstance(sources, list) else 0,
                cited_claim_count=cited_claim_count,
            )

    def _begin_step(self, run_id: str) -> str:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            if run.synthesis_completed_at is None:
                raise ApiError(
                    code="RESEARCH_SYNTHESIS_NOT_READY",
                    message="Research synthesis must complete before citation validation.",
                    status_code=409,
                )
            report = ResearchReportRepository(session).get_for_run(run_id)
            if report is None:
                raise ApiError(
                    code="RESEARCH_REPORT_DRAFT_MISSING",
                    message="The synthesized research report draft is missing.",
                    status_code=409,
                )
            steps = ResearchStepRepository(session)
            step = ResearchStepModel(
                id=str(uuid4()),
                run_id=run_id,
                step_key=CITATION_VALIDATION_STEP_KEY,
                status="running",
                attempt_no=steps.next_attempt_no(run_id, CITATION_VALIDATION_STEP_KEY),
                started_at=now,
                completed_at=None,
                error_code=None,
                metadata_json=None,
            )
            steps.add(step)
            run.current_step = CITATION_VALIDATION_STEP_KEY
            run.updated_at = now
            run.error_code = None
            session.commit()
            return step.id

    def _validate_and_persist(
        self,
        run_id: str,
        step_id: str,
    ) -> ResearchCitationValidationResult:
        now = utc_now()
        with self.storage.session() as session:
            run = self._require_run(session, run_id)
            report = ResearchReportRepository(session).get_for_run(run_id)
            if report is None:
                raise ApiError(
                    code="RESEARCH_REPORT_DRAFT_MISSING",
                    message="The synthesized research report draft is missing.",
                    status_code=409,
                )
            step = session.get(ResearchStepModel, step_id)
            if step is None:
                raise ApiError(
                    code="RESEARCH_CITATION_STATE_MISSING",
                    message="The citation validation step disappeared before persistence.",
                    status_code=409,
                )

            draft = self._decode_draft(report)
            claims = ResearchClaimRepository(session).list_for_run(run_id)
            claim_by_id = {claim.id: claim for claim in claims}
            relations = ResearchClaimRepository(session).evidence_for_claims(list(claim_by_id))
            relations_by_claim: dict[str, dict[str, list[str]]] = {
                claim_id: {"support": [], "conflict": []} for claim_id in claim_by_id
            }
            for relation in relations:
                bucket = relations_by_claim.get(relation.claim_id)
                if bucket is not None:
                    bucket[relation.relation].append(relation.evidence_id)

            output = self._draft_output(report, draft)
            ResearchSynthesisCoordinator.validate_claim_references(
                output,
                claim_by_id=claim_by_id,
                conflicted_claim_ids={
                    relation.claim_id for relation in relations if relation.relation == "conflict"
                },
            )
            ResearchSynthesisCoordinator.reject_model_citation_markers(output)

            referenced_claim_ids = self._draft_claim_ids(draft)
            evidence_ids = self._evidence_ids_for_claims(
                referenced_claim_ids,
                relations_by_claim=relations_by_claim,
            )
            evidence_by_id = {
                item.id: item for item in ResearchEvidenceRepository(session).list_for_run(run_id)
            }
            missing_evidence = evidence_ids - set(evidence_by_id)
            if missing_evidence:
                raise ApiError(
                    code="RESEARCH_CITATION_INVALID_EVIDENCE_REFERENCE",
                    message="The report ledger references evidence outside the current run.",
                    status_code=409,
                    details={"invalid_reference_count": len(missing_evidence)},
                )

            sources, evidence_to_label = self._build_sources(
                session=session,
                run=run,
                evidence=[evidence_by_id[evidence_id] for evidence_id in evidence_ids],
            )
            markdown, section_validation, validated_findings = self._render_report(
                report=report,
                draft=draft,
                claim_by_id=claim_by_id,
                relations_by_claim=relations_by_claim,
                evidence_to_label=evidence_to_label,
                sources=sources,
            )
            if run.contract_version >= 2:
                assessment = json.loads(run.assessment_json or "{}")
                scope = json.loads(run.scope_json or "{}")
                coverage_lines = [
                    f"- {item.get('criterion_id')}: {item.get('status')} - {item.get('reason', '')}"
                    for item in assessment.get("criteria", [])
                ]
                review_scope_markdown = (
                    "\n\n## Delivery / Review Scope\n\n"
                    f"研究目标: {run.query}\n\n"
                    f"证据版本: {run.evidence_revision}; 成果状态: {run.quality_status}; "
                    f"停止原因: {run.stop_reason or 'none'}。\n\n"
                    "自动语义审查仅作风险筛查, 独立人工正确性尚未评估。\n\n"
                    + "\n".join(coverage_lines)
                    + "\n\n用户给定条件: "
                    + json.dumps(scope.get("given_facts", []), ensure_ascii=False)
                    + "\n\n待验证假设: "
                    + json.dumps(scope.get("assumptions", []), ensure_ascii=False)
                    + "\n\n未知条件: "
                    + json.dumps(scope.get("unknowns", []), ensure_ascii=False)
                )
                # Scope metadata is user/model text, never a source-label channel.
                markdown += review_scope_markdown.replace("[", "&#91;").replace("]", "&#93;")
            normalized_markdown, used_sources = validate_answer_citations(
                markdown,
                sources,
                require_workspace_source=bool(sources),
            )
            if {source.label for source in used_sources} != {source.label for source in sources}:
                raise ApiError(
                    code="RESEARCH_CITATION_VALIDATION_INCOMPLETE",
                    message="The rendered research report did not preserve all validated sources.",
                    status_code=409,
                )

            validation_payload = {
                "status": "passed",
                "validator": "workspace-citation-v1",
                "claim_contract_version": REPORT_CLAIM_CONTRACT_VERSION,
                "validation_scope": "provenance_and_structure",
                "semantic_support": "not_assessed",
                "cited_claim_count": len(referenced_claim_ids),
                "source_count": len(sources),
                "sections": section_validation,
                "claim_relations": [
                    {
                        "claim_id": claim.id,
                        "classification": claim.classification,
                        "supporting_evidence_ids": relations_by_claim[claim.id]["support"],
                        "conflicting_evidence_ids": relations_by_claim[claim.id]["conflict"],
                    }
                    for claim in sorted(claim_by_id.values(), key=lambda item: item.ordinal)
                ],
                "sources": [
                    {
                        "label": source.label,
                        "evidence_id": self._evidence_id_for_label(
                            source.label,
                            evidence_to_label=evidence_to_label,
                        ),
                        "document_id": source.document_id,
                        "document_title": source.document_title,
                        "chunk_id": source.chunk_id,
                        "chunk_index": source.chunk_index,
                        "page": source.page,
                        "element_id": source.element_id,
                    }
                    for source in sources
                ],
            }
            findings_payload = {
                "schema_version": "research-report-v1",
                "executive_summary_claim_ids": draft["executive_summary_claim_ids"],
                "findings": validated_findings,
                "conflicts_uncertainty_claim_ids": draft["conflicts_uncertainty_claim_ids"],
                "conclusion_claim_ids": draft["conclusion_claim_ids"],
            }

            report.findings_json = json.dumps(
                findings_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            report.report_markdown = normalized_markdown
            report.citation_validation_json = json.dumps(
                validation_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            report.updated_at = now
            step.status = "completed"
            step.completed_at = now
            step.error_code = None
            step.metadata_json = json.dumps(
                {
                    "claim_contract_version": REPORT_CLAIM_CONTRACT_VERSION,
                    "cited_claim_count": len(referenced_claim_ids),
                    "source_count": len(sources),
                    "validation_status": "passed",
                    "validation_scope": "provenance_and_structure",
                    "semantic_support": "not_assessed",
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            run.current_step = "citation_validation.completed"
            run.updated_at = now
            run.error_code = None
            workspace_id = run.workspace_id
            report_id = report.id
            session.commit()

        result = ResearchCitationValidationResult(
            report_id=report_id,
            source_count=len(sources),
            cited_claim_count=len(referenced_claim_ids),
        )
        record_event(
            "research.citations.validated",
            component="research",
            workspace_id=workspace_id,
            operation_id=run_id,
            attributes={
                "report_id": report_id,
                "source_count": result.source_count,
                "cited_claim_count": result.cited_claim_count,
            },
        )
        return result

    def _build_sources(
        self,
        *,
        session: Session,
        run: ResearchRunModel,
        evidence: list[ResearchEvidenceItemModel],
    ) -> tuple[list[CitationSource], dict[str, str]]:
        documents = DocumentRepository(session)
        chunks = DocumentChunkRepository(session)
        sources: list[CitationSource] = []
        evidence_to_label: dict[str, str] = {}
        ordered = sorted(
            evidence,
            key=lambda item: (
                item.document_title_snapshot.casefold(),
                item.chunk_index,
                item.id,
            ),
        )
        for item in ordered:
            allowed = (
                None
                if run.allowed_document_ids_json is None
                else json.loads(run.allowed_document_ids_json)
            )
            if (
                run.contract_version >= 2
                and allowed is not None
                and item.document_id not in allowed
            ):
                raise ApiError(
                    code="RESEARCH_DOCUMENT_SCOPE_INVALID",
                    message="Citation crossed the selected research document scope.",
                    status_code=409,
                )
            if item.workspace_id != run.workspace_id or item.run_id != run.id:
                raise ApiError(
                    code="RESEARCH_WORKSPACE_ISOLATION_VIOLATION",
                    message="Research citation evidence crossed the active workspace boundary.",
                    status_code=409,
                )
            document = documents.get(item.document_id)
            chunk = chunks.get(item.chunk_id)
            if (
                document is None
                or chunk is None
                or document.workspace_id != run.workspace_id
                or chunk.workspace_id != run.workspace_id
                or chunk.document_id != item.document_id
                or document.archived_at is not None
                or document.status != "ready"
            ):
                raise ApiError(
                    code="RESEARCH_CITATION_SOURCE_INVALID",
                    message="A research citation no longer maps to valid Workspace evidence.",
                    status_code=409,
                )
            ordinal = len(sources) + 1
            if (
                run.contract_version >= 2
                and evidence_fingerprint(chunk.text) != item.normalized_fingerprint
            ):
                raise ApiError(
                    code="RESEARCH_CITATION_CONTENT_CHANGED",
                    message="Source content changed after research evidence was captured.",
                    status_code=409,
                )
            label = f"S{ordinal}"
            excerpt = " ".join(item.excerpt.split())
            if len(excerpt) > 320:
                excerpt = f"{excerpt[:317]}..."
            sources.append(
                CitationSource(
                    ordinal=ordinal,
                    label=label,
                    document_id=document.id,
                    document_title=document.title,
                    chunk_id=chunk.id,
                    chunk_index=chunk.chunk_index,
                    page=item.page,
                    element_id=item.element_id,
                    excerpt=excerpt,
                    text=chunk.text,
                )
            )
            evidence_to_label[item.id] = label
        return sources, evidence_to_label

    def _render_report(
        self,
        *,
        report: ResearchReportModel,
        draft: dict[str, object],
        claim_by_id: dict[str, ResearchClaimModel],
        relations_by_claim: dict[str, dict[str, list[str]]],
        evidence_to_label: dict[str, str],
        sources: list[CitationSource],
    ) -> tuple[str, list[dict[str, object]], list[dict[str, object]]]:
        section_validation: list[dict[str, object]] = []
        validated_findings: list[dict[str, object]] = []

        executive_ids = self._string_list(draft, "executive_summary_claim_ids")
        executive_markers, executive_evidence = self._markers_for_claims(
            executive_ids,
            relations_by_claim=relations_by_claim,
            evidence_to_label=evidence_to_label,
        )
        section_validation.append(
            self._section_record(
                "executive_summary",
                executive_ids,
                executive_evidence,
                executive_markers,
            )
        )

        findings_value = draft.get("findings")
        if not isinstance(findings_value, list):
            raise self._invalid_draft()
        finding_parts: list[str] = []
        for index, item in enumerate(findings_value, start=1):
            if not isinstance(item, dict):
                raise self._invalid_draft()
            title = item.get("title")
            synthesis = item.get("synthesis")
            claim_ids = item.get("claim_ids")
            if (
                not isinstance(title, str)
                or not isinstance(synthesis, str)
                or not isinstance(claim_ids, list)
            ):
                raise self._invalid_draft()
            normalized_claim_ids = [str(claim_id) for claim_id in claim_ids]
            markers, evidence_ids = self._markers_for_claims(
                normalized_claim_ids,
                relations_by_claim=relations_by_claim,
                evidence_to_label=evidence_to_label,
            )
            marker_text = self._marker_text(markers)
            finding_parts.append(f"### {title.strip()}\n\n{synthesis.strip()}{marker_text}")
            validated_findings.append(
                {
                    "ordinal": index,
                    "title": title.strip(),
                    "synthesis": synthesis.strip(),
                    "claim_ids": normalized_claim_ids,
                    "evidence_ids": evidence_ids,
                    "citations": markers,
                }
            )
            section_validation.append(
                self._section_record(
                    f"finding:{index}",
                    normalized_claim_ids,
                    evidence_ids,
                    markers,
                )
            )

        uncertainty_ids = self._string_list(draft, "conflicts_uncertainty_claim_ids")
        uncertainty_markers, uncertainty_evidence = self._markers_for_claims(
            uncertainty_ids,
            relations_by_claim=relations_by_claim,
            evidence_to_label=evidence_to_label,
        )
        section_validation.append(
            self._section_record(
                "conflicts_uncertainty",
                uncertainty_ids,
                uncertainty_evidence,
                uncertainty_markers,
            )
        )

        conclusion_ids = self._string_list(draft, "conclusion_claim_ids")
        conclusion_markers, conclusion_evidence = self._markers_for_claims(
            conclusion_ids,
            relations_by_claim=relations_by_claim,
            evidence_to_label=evidence_to_label,
        )
        section_validation.append(
            self._section_record(
                "conclusion",
                conclusion_ids,
                conclusion_evidence,
                conclusion_markers,
            )
        )

        evidence_lines: list[str] = []
        for claim in sorted(claim_by_id.values(), key=lambda item: item.ordinal):
            markers, _ = self._markers_for_claims(
                [claim.id],
                relations_by_claim=relations_by_claim,
                evidence_to_label=evidence_to_label,
            )
            label = claim.classification.replace("_", " ")
            evidence_lines.append(
                f"- Claim {claim.ordinal} ({label}): {claim.claim.strip()}"
                f"{self._marker_text(markers)}"
            )

        source_lines = [self._source_line(source) for source in sources]
        findings_text = "\n\n".join(finding_parts) or (
            "本报告没有事实发现条目。不能形成有证据支持的正向结论。请参阅 Conflicts / Uncertainty。"
        )
        markdown = (
            "# Research Report\n\n"
            "## Executive Summary\n\n"
            f"{report.executive_summary.strip()}{self._marker_text(executive_markers)}\n\n"
            "## Findings\n\n"
            f"{findings_text}\n\n"
            "## Evidence\n\n"
            f"{'\n'.join(evidence_lines)}\n\n"
            "## Conflicts / Uncertainty\n\n"
            f"{report.conflicts_uncertainty.strip()}"
            f"{self._marker_text(uncertainty_markers)}\n\n"
            "## Conclusion\n\n"
            f"{report.conclusion.strip()}{self._marker_text(conclusion_markers)}\n\n"
            "## Sources\n\n"
            f"{'\n'.join(source_lines) if source_lines else '- No validated Workspace sources.'}"
        ).strip()
        return markdown, section_validation, validated_findings

    @staticmethod
    def _markers_for_claims(
        claim_ids: list[str],
        *,
        relations_by_claim: dict[str, dict[str, list[str]]],
        evidence_to_label: dict[str, str],
    ) -> tuple[list[str], list[str]]:
        evidence_ids: list[str] = []
        for claim_id in claim_ids:
            relations = relations_by_claim.get(claim_id, {"support": [], "conflict": []})
            for relation in ("support", "conflict"):
                for evidence_id in relations[relation]:
                    if evidence_id not in evidence_ids:
                        evidence_ids.append(evidence_id)
        labels = [evidence_to_label[evidence_id] for evidence_id in evidence_ids]
        return labels, evidence_ids

    @staticmethod
    def _marker_text(labels: list[str]) -> str:
        if not labels:
            return ""
        return " " + "".join(f"[{label}]" for label in labels)

    @staticmethod
    def _section_record(
        section: str,
        claim_ids: list[str],
        evidence_ids: list[str],
        labels: list[str],
    ) -> dict[str, object]:
        return {
            "section": section,
            "claim_ids": claim_ids,
            "evidence_ids": evidence_ids,
            "citations": labels,
        }

    @staticmethod
    def _source_line(source: CitationSource) -> str:
        location: list[str] = [f"chunk={source.chunk_index}"]
        if source.page is not None:
            location.append(f"page={source.page}")
        if source.element_id is not None:
            location.append(f"element={source.element_id}")
        return f"- [{source.label}] {source.document_title} ({', '.join(location)})"

    @staticmethod
    def _evidence_ids_for_claims(
        claim_ids: set[str],
        *,
        relations_by_claim: dict[str, dict[str, list[str]]],
    ) -> set[str]:
        result: set[str] = set()
        for claim_id in claim_ids:
            relations = relations_by_claim.get(claim_id)
            if relations is None:
                continue
            result.update(relations["support"])
            result.update(relations["conflict"])
        return result

    @staticmethod
    def _draft_claim_ids(draft: dict[str, object]) -> set[str]:
        result: set[str] = set()
        for key in (
            "executive_summary_claim_ids",
            "conflicts_uncertainty_claim_ids",
            "conclusion_claim_ids",
        ):
            value = draft.get(key)
            if not isinstance(value, list):
                raise ResearchCitationValidator._invalid_draft()
            result.update(str(item) for item in value)
        findings = draft.get("findings")
        if not isinstance(findings, list):
            raise ResearchCitationValidator._invalid_draft()
        for finding in findings:
            if not isinstance(finding, dict) or not isinstance(finding.get("claim_ids"), list):
                raise ResearchCitationValidator._invalid_draft()
            result.update(str(item) for item in finding["claim_ids"])
        return result

    @staticmethod
    def _string_list(draft: dict[str, object], key: str) -> list[str]:
        value = draft.get(key)
        if not isinstance(value, list):
            raise ResearchCitationValidator._invalid_draft()
        return [str(item) for item in value]

    @staticmethod
    def _decode_draft(report: ResearchReportModel) -> dict[str, object]:
        try:
            payload = json.loads(report.findings_json)
        except json.JSONDecodeError as error:
            raise ResearchCitationValidator._invalid_draft() from error
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != "research-report-draft-v1"
        ):
            raise ResearchCitationValidator._invalid_draft()
        return payload

    @staticmethod
    def _draft_output(
        report: ResearchReportModel,
        draft: dict[str, object],
    ) -> ResearchReportDraftOutput:
        payload = {key: value for key, value in draft.items() if key != "schema_version"}
        payload.update(
            executive_summary=report.executive_summary,
            conflicts_uncertainty=report.conflicts_uncertainty,
            conclusion=report.conclusion,
        )
        try:
            return ResearchReportDraftOutput.model_validate(payload)
        except ValidationError as error:
            raise ResearchCitationValidator._invalid_draft() from error

    @staticmethod
    def _evidence_id_for_label(
        label: str,
        *,
        evidence_to_label: dict[str, str],
    ) -> str:
        for evidence_id, candidate in evidence_to_label.items():
            if candidate == label:
                return evidence_id
        raise ApiError(
            code="RESEARCH_CITATION_VALIDATION_INCOMPLETE",
            message="A validated citation label lost its EvidenceItem mapping.",
            status_code=409,
        )

    @staticmethod
    def _invalid_draft() -> ApiError:
        return ApiError(
            code="RESEARCH_REPORT_DRAFT_INVALID",
            message="The persisted research report draft has an invalid structure.",
            status_code=409,
        )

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
    def _require_run(session: Session, run_id: str) -> ResearchRunModel:
        run = session.get(ResearchRunModel, run_id)
        if run is None:
            raise ApiError(
                code="RESEARCH_RUN_NOT_FOUND",
                message="The research run does not exist.",
                status_code=404,
            )
        return run

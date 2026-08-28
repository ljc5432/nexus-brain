from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, Field

from nexus_core.knowledge.document_ir import DocumentElement, DocumentIR, ElementKind
from nexus_core.knowledge.structured_chunker import ChunkPlan, ChunkQualityMetrics

QUALITY_REPORT_SCHEMA_VERSION = "nexus-ingestion-quality/v2"

QualityStatus = Literal["pass", "warning", "fail"]
QualitySeverity = Literal["info", "warning", "error"]


class QualityWarning(BaseModel):
    code: str = Field(min_length=1, max_length=120)
    severity: QualitySeverity
    message: str = Field(min_length=1, max_length=500)


class ParsingQuality(BaseModel):
    success: bool
    parser_id: str
    document_ir_schema: str
    parsing_ms: int | None = Field(default=None, ge=0)
    element_count: int = Field(ge=0)
    page_count: int = Field(ge=0)
    sheet_count: int = Field(ge=0)
    searchable_chars: int = Field(ge=0)
    reading_order_consistent: bool


class StructureCoverageQuality(BaseModel):
    element_counts: dict[str, int]
    text_coverage: float = Field(ge=0.0, le=1.0)
    table_coverage: float = Field(ge=0.0, le=1.0)
    formula_coverage: float = Field(ge=0.0, le=1.0)
    image_coverage: float = Field(ge=0.0, le=1.0)


class OcrQuality(BaseModel):
    used: bool
    strategy: str | None = None


class ChunkingQuality(BaseModel):
    strategy_id: str
    chunking_ms: int | None = Field(default=None, ge=0)
    chunk_count: int = Field(ge=0)
    average_chars: float = Field(ge=0.0)
    min_chars: int = Field(ge=0)
    max_chars: int = Field(ge=0)
    oversized_rate: float = Field(ge=0.0, le=1.0)
    undersized_rate: float = Field(ge=0.0, le=1.0)
    duplicate_chunk_ratio: float = Field(ge=0.0, le=1.0)
    source_element_coverage: float = Field(ge=0.0, le=1.0)
    heading_context_coverage: float = Field(ge=0.0, le=1.0)
    split_element_count: int = Field(ge=0)
    atomic_split_count: int = Field(ge=0)
    heuristic_score: int = Field(ge=0, le=100)


class IngestionQualityReport(BaseModel):
    schema_version: str = QUALITY_REPORT_SCHEMA_VERSION
    status: QualityStatus
    parsing: ParsingQuality
    coverage: StructureCoverageQuality
    ocr: OcrQuality
    chunking: ChunkingQuality
    warnings: list[QualityWarning] = Field(default_factory=list)


class _PersistedChunkQuality(BaseModel):
    chunk_count: int
    average_chars: float
    min_chars: int
    max_chars: int
    oversized_rate: float
    undersized_rate: float
    duplicate_chunk_ratio: float
    source_element_coverage: float
    heading_context_coverage: float
    split_element_count: int
    atomic_split_count: int
    heuristic_score: int
    warnings: list[str] = Field(default_factory=list)


class _PersistedChunkProvenance(BaseModel):
    parent_key: str


class _PersistedChunk(BaseModel):
    char_count: int = Field(ge=0)
    provenance: _PersistedChunkProvenance


class _PersistedChunkPlan(BaseModel):
    schema_version: str
    strategy_id: str
    target_size_chars: int
    overlap_chars: int
    chunks: list[_PersistedChunk] = Field(default_factory=list)
    quality: _PersistedChunkQuality


def evaluate_ingestion_quality(
    document: DocumentIR,
    chunk_plan: ChunkPlan,
    *,
    parsing_ms: int | None = None,
    chunking_ms: int | None = None,
) -> IngestionQualityReport:
    """Build deterministic ingestion-quality metrics from parser and chunking outputs.

    Coverage here measures structural completeness inside Nexus Document IR, not recall against an
    external ground-truth document. That distinction keeps the metric deterministic and suitable
    for local regression tests while avoiding claims the parser cannot prove by itself.
    """

    element_counts = Counter(element.kind.value for element in document.elements)
    pages = [element.location.page for element in document.elements if element.location.page]
    sheets = [element.location.sheet for element in document.elements if element.location.sheet]
    reading_order_consistent = all(right >= left for left, right in pairwise(pages))

    searchable_chars = sum(
        len(DocumentIR.render_element(element))
        for element in document.elements
        if DocumentIR.render_element(element)
    )

    coverage = StructureCoverageQuality(
        element_counts=dict(sorted(element_counts.items())),
        text_coverage=_coverage_ratio(
            document,
            {
                ElementKind.HEADING,
                ElementKind.PARAGRAPH,
                ElementKind.LIST_ITEM,
                ElementKind.CODE,
            },
            _text_element_complete,
        ),
        table_coverage=_coverage_ratio(document, {ElementKind.TABLE}, _table_element_complete),
        formula_coverage=_coverage_ratio(
            document,
            {ElementKind.FORMULA},
            _formula_element_complete,
        ),
        image_coverage=_coverage_ratio(
            document,
            {ElementKind.IMAGE, ElementKind.CHART},
            _image_element_complete,
        ),
    )

    quality = chunk_plan.quality
    warnings = _warnings(
        coverage=coverage,
        reading_order_consistent=reading_order_consistent,
        chunk_plan=chunk_plan,
    )
    status: QualityStatus
    if any(item.severity == "error" for item in warnings):
        status = "fail"
    elif warnings:
        status = "warning"
    else:
        status = "pass"

    return IngestionQualityReport(
        status=status,
        parsing=ParsingQuality(
            success=True,
            parser_id=document.parser_id,
            document_ir_schema=document.schema_version,
            parsing_ms=parsing_ms,
            element_count=len(document.elements),
            page_count=len(set(pages)),
            sheet_count=len(set(sheets)),
            searchable_chars=searchable_chars,
            reading_order_consistent=reading_order_consistent,
        ),
        coverage=coverage,
        ocr=OcrQuality(
            used=bool(document.metadata.get("ocr_enabled", False)),
            strategy=_optional_text(document.metadata.get("ocr_strategy")),
        ),
        chunking=ChunkingQuality(
            strategy_id=chunk_plan.strategy_id,
            chunking_ms=chunking_ms,
            chunk_count=quality.chunk_count,
            average_chars=quality.average_chars,
            min_chars=quality.min_chars,
            max_chars=quality.max_chars,
            oversized_rate=quality.oversized_rate,
            undersized_rate=quality.undersized_rate,
            duplicate_chunk_ratio=quality.duplicate_chunk_ratio,
            source_element_coverage=quality.source_element_coverage,
            heading_context_coverage=quality.heading_context_coverage,
            split_element_count=quality.split_element_count,
            atomic_split_count=quality.atomic_split_count,
            heuristic_score=quality.heuristic_score,
        ),
        warnings=warnings,
    )


def evaluate_ingestion_quality_from_payload(
    document: DocumentIR,
    payload: dict[str, object],
) -> IngestionQualityReport:
    """Rebuild a report for S4.5 artifacts created before quality-report persistence existed."""

    persisted = _PersistedChunkPlan.model_validate(payload)
    undersized_rate = _parent_aware_undersized_rate(persisted)
    heuristic_score = _heuristic_score(
        oversized_rate=persisted.quality.oversized_rate,
        undersized_rate=undersized_rate,
        source_element_coverage=persisted.quality.source_element_coverage,
        heading_context_coverage=persisted.quality.heading_context_coverage,
        duplicate_chunk_ratio=persisted.quality.duplicate_chunk_ratio,
        atomic_split_count=persisted.quality.atomic_split_count,
    )
    quality = ChunkQualityMetrics(
        chunk_count=persisted.quality.chunk_count,
        average_chars=persisted.quality.average_chars,
        min_chars=persisted.quality.min_chars,
        max_chars=persisted.quality.max_chars,
        oversized_rate=persisted.quality.oversized_rate,
        undersized_rate=undersized_rate,
        duplicate_chunk_ratio=persisted.quality.duplicate_chunk_ratio,
        source_element_coverage=persisted.quality.source_element_coverage,
        heading_context_coverage=persisted.quality.heading_context_coverage,
        split_element_count=persisted.quality.split_element_count,
        atomic_split_count=persisted.quality.atomic_split_count,
        heuristic_score=heuristic_score,
        warnings=tuple(persisted.quality.warnings),
    )
    plan = ChunkPlan(
        schema_version=persisted.schema_version,
        strategy_id=persisted.strategy_id,
        target_size_chars=persisted.target_size_chars,
        overlap_chars=persisted.overlap_chars,
        parents=(),
        chunks=(),
        quality=quality,
    )
    return evaluate_ingestion_quality(document, plan)


def _parent_aware_undersized_rate(plan: _PersistedChunkPlan) -> float:
    if not plan.chunks:
        return plan.quality.undersized_rate

    threshold = max(80, int(plan.target_size_chars * 0.2))
    parent_counts = Counter(chunk.provenance.parent_key for chunk in plan.chunks)
    undersized = sum(
        chunk.char_count < threshold and parent_counts[chunk.provenance.parent_key] > 1
        for chunk in plan.chunks
    )
    return round(undersized / len(plan.chunks), 4)


def _heuristic_score(
    *,
    oversized_rate: float,
    undersized_rate: float,
    source_element_coverage: float,
    heading_context_coverage: float,
    duplicate_chunk_ratio: float,
    atomic_split_count: int,
) -> int:
    penalty = (
        oversized_rate * 20
        + undersized_rate * 10
        + (1.0 - source_element_coverage) * 30
        + (1.0 - heading_context_coverage) * 15
        + duplicate_chunk_ratio * 20
        + min(atomic_split_count * 5, 20)
    )
    return max(0, min(100, round(100 - penalty)))


def _coverage_ratio(
    document: DocumentIR,
    kinds: set[ElementKind],
    predicate: Callable[[DocumentElement], bool],
) -> float:
    selected = [element for element in document.elements if element.kind in kinds]
    if not selected:
        return 1.0
    complete = sum(predicate(element) for element in selected)
    return round(complete / len(selected), 4)


def _text_element_complete(element: DocumentElement) -> bool:
    return bool(DocumentIR.render_element(element).strip())


def _table_element_complete(element: DocumentElement) -> bool:
    table = element.table
    if table is None:
        return False
    return bool(table.headers or table.rows or (table.caption or "").strip())


def _formula_element_complete(element: DocumentElement) -> bool:
    formula = element.formula
    if formula is None:
        return False
    return any(
        bool((value or "").strip())
        for value in (formula.latex, formula.mathml, formula.omml, formula.source_text)
    )


def _image_element_complete(element: DocumentElement) -> bool:
    image = element.image
    if image is None:
        return False
    return any(
        bool((value or "").strip()) for value in (image.asset_ref, image.caption, image.description)
    )


def _warnings(
    *,
    coverage: StructureCoverageQuality,
    reading_order_consistent: bool,
    chunk_plan: ChunkPlan,
) -> list[QualityWarning]:
    warnings: list[QualityWarning] = []

    if not reading_order_consistent:
        warnings.append(
            QualityWarning(
                code="READING_ORDER_PAGE_REGRESSION",
                severity="warning",
                message="Document element page order moves backwards at least once.",
            )
        )

    coverage_fields = {
        "TEXT_STRUCTURE_INCOMPLETE": coverage.text_coverage,
        "TABLE_STRUCTURE_INCOMPLETE": coverage.table_coverage,
        "FORMULA_STRUCTURE_INCOMPLETE": coverage.formula_coverage,
        "IMAGE_STRUCTURE_INCOMPLETE": coverage.image_coverage,
    }
    for code, value in coverage_fields.items():
        if value < 1.0:
            warnings.append(
                QualityWarning(
                    code=code,
                    severity="warning",
                    message=f"Structured IR completeness is {value:.1%} for this element family.",
                )
            )

    quality = chunk_plan.quality
    if quality.oversized_rate > 0:
        warnings.append(
            QualityWarning(
                code="CHUNK_OVERSIZED",
                severity="warning",
                message=f"{quality.oversized_rate:.1%} of chunks exceed the target-size tolerance.",
            )
        )
    if quality.undersized_rate > 0:
        warnings.append(
            QualityWarning(
                code="CHUNK_UNDERSIZED",
                severity="warning",
                message=(
                    f"{quality.undersized_rate:.1%} of chunks are unusually small "
                    "after splitting a section."
                ),
            )
        )
    if quality.duplicate_chunk_ratio > 0:
        warnings.append(
            QualityWarning(
                code="CHUNK_DUPLICATE",
                severity="warning",
                message=f"Duplicate chunk ratio is {quality.duplicate_chunk_ratio:.1%}.",
            )
        )
    if quality.source_element_coverage < 1.0:
        warnings.append(
            QualityWarning(
                code="CHUNK_SOURCE_COVERAGE_INCOMPLETE",
                severity="error",
                message=(
                    "Chunk provenance does not cover every searchable source element "
                    f"({quality.source_element_coverage:.1%})."
                ),
            )
        )
    if quality.heading_context_coverage < 1.0:
        warnings.append(
            QualityWarning(
                code="CHUNK_HEADING_CONTEXT_INCOMPLETE",
                severity="warning",
                message=(
                    "Some section chunks do not retain heading context "
                    f"({quality.heading_context_coverage:.1%})."
                ),
            )
        )
    if quality.atomic_split_count > 0:
        warnings.append(
            QualityWarning(
                code="CHUNK_ATOMIC_ELEMENT_SPLIT",
                severity="warning",
                message=(
                    f"{quality.atomic_split_count} table/formula/image/chart/code chunk(s) "
                    "required fallback splitting."
                ),
            )
        )

    return warnings


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None

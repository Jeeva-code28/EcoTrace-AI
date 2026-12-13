"""Evidence Viewer service for retrieving full provenance of extracted evidence records."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from database import EcoTraceRepository


@dataclass
class EvidenceView:
    """Complete traceable evidence record with document provenance."""

    evidence_id: str
    document_id: str
    source_document: str
    source_reference: str
    page_number: int | None
    sheet_name: str | None
    cell_reference: str | None
    source_text: str
    metric_name: str | None
    metric_category: str | None
    value_raw: str | None
    value_numeric: str | None
    unit: str | None
    company: str | None
    reporting_year: str | None
    reporting_period: str | None
    extraction_method: str
    extraction_confidence: float
    source_type: str
    source_url: str | None
    document_hash: str
    is_duplicate: bool
    facility: str | None = None
    organisational_boundary: str | None = None


def format_source_reference(row: dict[str, Any]) -> str:
    """Build a human-readable citation reference (Page N or Sheet ! Cell)."""
    parts: list[str] = [str(row.get("source_document") or "Unknown source")]
    if row.get("page_number"):
        parts.append(f"Page {row['page_number']}")
    if row.get("sheet_name"):
        parts.append(f"Sheet '{row['sheet_name']}'")
    if row.get("cell_reference"):
        parts.append(str(row["cell_reference"]))
    return " · ".join(parts)


class EvidenceService:
    """Provides evidence inspection and provenance lookup for UI and verification agents."""

    def __init__(self, repo: EcoTraceRepository) -> None:
        self.repo = repo

    def get_evidence_view(self, evidence_id: str) -> EvidenceView | None:
        row = self.repo.get_evidence(evidence_id)
        if not row:
            return None
        return self._to_view(row)

    def list_evidence_views(
        self,
        *,
        document_id: str | None = None,
        category: str | None = None,
        company: str | None = None,
        reporting_period: str | None = None,
        limit: int = 500,
    ) -> list[EvidenceView]:
        rows = self.repo.list_evidence(
            document_id=document_id,
            limit=limit,
            company=company,
            reporting_period=reporting_period,
        )
        views = [self._to_view(r) for r in rows]
        if category and category != "All":
            views = [v for v in views if v.metric_category == category]
        return views

    @staticmethod
    def _to_view(row: dict[str, Any]) -> EvidenceView:
        return EvidenceView(
            evidence_id=row["evidence_id"],
            document_id=row["document_id"],
            source_document=row["source_document"],
            source_reference=format_source_reference(row),
            page_number=row.get("page_number"),
            sheet_name=row.get("sheet_name"),
            cell_reference=row.get("cell_reference"),
            source_text=row["source_text"],
            metric_name=row.get("metric_name"),
            metric_category=row.get("metric_category"),
            value_raw=row.get("value_raw"),
            value_numeric=row.get("value_numeric"),
            unit=row.get("unit"),
            company=row.get("company"),
            reporting_year=row.get("reporting_year"),
            reporting_period=row.get("reporting_period"),
            facility=row.get("facility"),
            organisational_boundary=row.get("organisational_boundary"),
            extraction_method=row["extraction_method"],
            extraction_confidence=float(row.get("extraction_confidence") or 0.0),
            source_type=row.get("source_type") or "primary",
            source_url=row.get("source_url"),
            document_hash=row["document_hash"],
            is_duplicate=bool(row.get("is_duplicate")),
        )

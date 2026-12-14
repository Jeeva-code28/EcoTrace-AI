"""Normalize PDF, Excel, and Word extractions into structured ESG evidence records."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.exceptions import ExtractionError
from core.security import compute_sha256_bytes
from database.models import DocumentRecord, EvidenceRecord
from database.repositories import new_id
from ingestion.excel_reader import ExcelExtractionResult, extract_excel
from ingestion.pdf_reader import PDFExtractionResult, extract_pdf
from ingestion.word_reader import DocxExtractionResult, extract_word

_METRIC_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("Scope 1 GHG emissions", "Environmental", re.compile(r"\bscope\s*1\b", re.I)),
    ("Scope 2 GHG emissions", "Environmental", re.compile(r"\bscope\s*2\b", re.I)),
    ("Scope 3 GHG emissions", "Environmental", re.compile(r"\bscope\s*3\b", re.I)),
    ("Electricity consumption", "Environmental", re.compile(r"\belectricity|purchased\s+power|grid\s+power\b", re.I)),
    ("Renewable energy", "Environmental", re.compile(r"\brenewable\s+energy|solar|wind\s+power\b", re.I)),
    ("Total energy consumption", "Environmental", re.compile(r"\benergy\s+consumption|total\s+energy|fuel\s+consumption\b", re.I)),
    ("Water withdrawal", "Environmental", re.compile(r"\bwater\s+withdrawal|water\s+consumption|freshwater\b", re.I)),
    ("Wastewater recycled", "Environmental", re.compile(r"\bwastewater|water\s+recycl", re.I)),
    ("Waste generated", "Environmental", re.compile(r"\bhazardous\s+waste|non-hazardous\s+waste|waste\s+generated|e-waste\b", re.I)),
    ("Workforce diversity", "Social", re.compile(r"\bwomen|female|gender\s+diversity|workforce|employees\b", re.I)),
    ("Occupational health & safety", "Social", re.compile(r"\bltifr|lost\s+time\s+injury|fatalit|safety\s+training\b", re.I)),
    ("Training & development", "Social", re.compile(r"\btraining\s+hours|skill\s+upgradation\b", re.I)),
    ("Board governance & oversight", "Governance", re.compile(r"\b(board\s+of\s+directors|board\s+oversight|esg\s+committee|independent\s+directors|ethics|whistleblower|anti-bribery)\b", re.I)),
)

_YEAR_RANGE_PATTERN = re.compile(r"\b(?:FY\s*)?(?:19|20)\d{2}\s*[-–/]\s*\d{2,4}\b", re.IGNORECASE)
_SCOPE_LABEL_PATTERN = re.compile(r"\bscope\s*[123]\b", re.IGNORECASE)

_NUMBER_UNIT_PATTERN = re.compile(
    r"(?<![\d.])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
    r"(?:(\b(?:tco2e|kgco2e|mtco2e|mwh|kwh|gwh|gj|tj|mj|kl|ml|m3|litres|liters|tonnes|mt|kg|inr|usd|hours|fte)\b|%))?",
    re.IGNORECASE,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _infer_metric_and_category(text: str) -> tuple[str | None, str | None]:
    """Select the primary ESG metric whose first mention appears earliest in the text."""
    best: tuple[int, str, str] | None = None
    for metric_name, category, pattern in _METRIC_RULES:
        match = pattern.search(text)
        if match:
            candidate = (match.start(), metric_name, category)
            if best is None or candidate[0] < best[0]:
                best = candidate
    if best:
        return best[1], best[2]
    return None, None


def _extract_numeric_and_unit(text: str) -> tuple[str | None, str | None, str | None]:
    """Extract first plausible value_raw, normalized numeric string, and unit without mutating source."""
    cleaned_text = _SCOPE_LABEL_PATTERN.sub(" ", _YEAR_RANGE_PATTERN.sub(" ", text))
    for match in _NUMBER_UNIT_PATTERN.finditer(cleaned_text):
        num_raw = match.group(1)
        unit = match.group(2)
        cleaned_num = num_raw.replace(",", "")
        # Skip plain 4-digit years like 2022/2023/2024 or Scope labels when no unit is attached
        if unit is None and re.fullmatch(r"(?:19|20)\d{2}", cleaned_num):
            continue
        return num_raw, cleaned_num, unit
    return None, None, None


def _chunk_pdf_text(text: str, max_chars: int = 1200) -> list[str]:
    """Split a PDF page into coherent paragraph-preserving chunks for retrieval."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [line.strip() for line in text.splitlines() if line.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for para in paragraphs:
        if current and current_len + len(para) + 1 > max_chars:
            chunks.append("\n".join(current))
            current = [para]
            current_len = len(para)
        else:
            current.append(para)
            current_len += len(para) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


@dataclass
class ProcessedDocumentOutput:
    """Output bundle produced by processing any supported document."""

    extraction_status: str
    page_count: int | None
    evidence_records: list[EvidenceRecord]
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class DocumentProcessor:
    """Converts PDF, Excel, and Word documents into normalized ESG EvidenceRecords."""

    def process(
        self,
        doc: DocumentRecord,
        file_path: Path,
        existing_content_hashes: set[str] | None = None,
    ) -> ProcessedDocumentOutput:
        ext = doc.file_extension.lower()
        seen_hashes = set(existing_content_hashes or ())
        now_iso = _utc_now_iso()

        if ext == ".pdf":
            pdf_res = extract_pdf(file_path)
            return self._normalize_pdf(doc, pdf_res, seen_hashes, now_iso)
        if ext in {".xlsx", ".xlsm"}:
            xls_res = extract_excel(file_path)
            return self._normalize_excel(doc, xls_res, seen_hashes, now_iso)
        if ext == ".docx":
            doc_res = extract_word(file_path)
            return self._normalize_word(doc, doc_res, seen_hashes, now_iso)
        raise ExtractionError(f"Unsupported document extension for extraction: {ext}")

    def _make_evidence(
        self,
        doc: DocumentRecord,
        source_text: str,
        extraction_method: str,
        confidence: float,
        seen_hashes: set[str],
        now_iso: str,
        *,
        page_number: int | None = None,
        sheet_name: str | None = None,
        cell_reference: str | None = None,
        value_raw: str | None = None,
        value_numeric: str | None = None,
        unit: str | None = None,
        metric_name: str | None = None,
        metric_category: str | None = None,
    ) -> EvidenceRecord:
        inferred_metric, inferred_cat = _infer_metric_and_category(source_text)
        m_name = metric_name or inferred_metric
        m_cat = metric_category or inferred_cat or "General ESG"
        if value_raw is None:
            value_raw, value_numeric, inferred_unit = _extract_numeric_and_unit(source_text)
            unit = unit or inferred_unit

        c_hash = compute_sha256_bytes(source_text.strip().encode("utf-8"))
        is_dup = c_hash in seen_hashes
        seen_hashes.add(c_hash)

        return EvidenceRecord(
            evidence_id=new_id("ev"),
            document_id=doc.document_id,
            company=doc.company,
            metric_name=m_name,
            metric_category=m_cat,
            value_raw=value_raw,
            value_numeric=value_numeric,
            unit=unit,
            reporting_year=doc.reporting_year,
            reporting_period=doc.reporting_period,
            facility=(doc.metadata or {}).get("facility"),
            organisational_boundary=(doc.metadata or {}).get("organisational_boundary"),
            source_type="primary" if doc.source_type == "uploaded_document" else doc.source_type,
            source_url=doc.source_url,
            source_document=doc.original_filename,
            page_number=page_number,
            sheet_name=sheet_name,
            cell_reference=cell_reference,
            source_text=source_text,
            content_hash=c_hash,
            extraction_method=extraction_method,
            extraction_confidence=confidence,
            extraction_timestamp=now_iso,
            document_hash=doc.file_hash,
            is_duplicate=is_dup,
        )

    def _normalize_pdf(
        self,
        doc: DocumentRecord,
        res: PDFExtractionResult,
        seen_hashes: set[str],
        now_iso: str,
    ) -> ProcessedDocumentOutput:
        records: list[EvidenceRecord] = []
        for page in res.pages:
            if not page.has_digital_text or not page.text:
                continue
            for chunk in _chunk_pdf_text(page.text):
                records.append(
                    self._make_evidence(
                        doc,
                        source_text=chunk,
                        extraction_method=page.extraction_method,
                        confidence=0.88,
                        seen_hashes=seen_hashes,
                        now_iso=now_iso,
                        page_number=page.page_number,
                    )
                )

        if res.page_count == 0 or not res.has_any_digital_text:
            status = "EMPTY_OR_UNREADABLE"
        elif res.unreadable_pages:
            status = "PARTIAL_WITH_WARNINGS"
        else:
            status = "EXTRACTED"

        return ProcessedDocumentOutput(
            extraction_status=status,
            page_count=res.page_count,
            evidence_records=records,
            warnings=res.warnings,
            metadata={
                "pdf_metadata": res.metadata,
                "unreadable_pages": res.unreadable_pages,
            },
        )

    def _normalize_excel(
        self,
        doc: DocumentRecord,
        res: ExcelExtractionResult,
        seen_hashes: set[str],
        now_iso: str,
    ) -> ProcessedDocumentOutput:
        records: list[EvidenceRecord] = []
        for sheet in res.sheets:
            rows_with_numeric = {c.row_index for c in sheet.cells if c.is_numeric or c.formula is not None}
            for cell in sheet.cells:
                # Skip pure header row text unless numeric or formula
                if cell.row_index == 1 and not cell.is_numeric and cell.formula is None:
                    continue
                # Skip pure row-label cells in col 1 when the row has numeric/formula value cells
                if cell.col_index == 1 and cell.row_index in rows_with_numeric and not cell.is_numeric and cell.formula is None:
                    continue
                context_parts = [
                    f"Sheet: {cell.sheet_name} ({cell.sheet_state})",
                    f"Cell: {cell.cell_reference}",
                ]
                if cell.row_label:
                    context_parts.append(f"Row: {cell.row_label}")
                if cell.column_header:
                    context_parts.append(f"Column: {cell.column_header}")

                if cell.formula is not None:
                    val_display = (
                        f"{cell.cached_value} [formula: {cell.formula}]"
                        if cell.cached_value is not None
                        else f"[uncached formula: {cell.formula}]"
                    )
                    raw_str = cell.formula
                    num_str = (
                        str(cell.cached_value)
                        if isinstance(cell.cached_value, (int, float))
                        else None
                    )
                else:
                    val_display = str(cell.raw_value)
                    raw_str = str(cell.raw_value)
                    num_str = str(cell.raw_value) if cell.is_numeric else None

                context_parts.append(f"Value: {val_display}")
                if cell.detected_unit:
                    context_parts.append(f"Unit: {cell.detected_unit}")

                source_text = " | ".join(context_parts)
                confidence = 0.92 if cell.formula_status != "UNCACHED_FORMULA_VALUE" else 0.70
                records.append(
                    self._make_evidence(
                        doc,
                        source_text=source_text,
                        extraction_method=f"openpyxl_{cell.formula_status.lower()}",
                        confidence=confidence,
                        seen_hashes=seen_hashes,
                        now_iso=now_iso,
                        sheet_name=cell.sheet_name,
                        cell_reference=cell.cell_reference,
                        value_raw=raw_str,
                        value_numeric=num_str,
                        unit=cell.detected_unit,
                    )
                )

        if not records:
            status = "EMPTY_OR_UNREADABLE"
        elif res.uncached_formula_cells:
            status = "PARTIAL_WITH_WARNINGS"
        else:
            status = "EXTRACTED"

        return ProcessedDocumentOutput(
            extraction_status=status,
            page_count=res.sheet_count,
            evidence_records=records,
            warnings=res.warnings,
            metadata={
                "hidden_sheets": res.hidden_sheets,
                "uncached_formula_cells": res.uncached_formula_cells,
            },
        )

    def _normalize_word(
        self,
        doc: DocumentRecord,
        res: DocxExtractionResult,
        seen_hashes: set[str],
        now_iso: str,
    ) -> ProcessedDocumentOutput:
        records: list[EvidenceRecord] = []
        for para in res.paragraphs:
            if len(para.text) < 10 and not any(ch.isdigit() for ch in para.text):
                continue
            records.append(
                self._make_evidence(
                    doc,
                    source_text=para.text,
                    extraction_method="python_docx_paragraph",
                    confidence=0.86,
                    seen_hashes=seen_hashes,
                    now_iso=now_iso,
                    cell_reference=f"Paragraph {para.index}",
                )
            )
        for row in res.table_rows:
            if row.row_index == 1 and not any(any(ch.isdigit() for ch in c) for c in row.cells):
                continue
            records.append(
                self._make_evidence(
                    doc,
                    source_text=row.row_text,
                    extraction_method="python_docx_table",
                    confidence=0.92,
                    seen_hashes=seen_hashes,
                    now_iso=now_iso,
                    cell_reference=row.cell_reference,
                )
            )

        status = "EXTRACTED" if records else "EMPTY_OR_UNREADABLE"
        return ProcessedDocumentOutput(
            extraction_status=status,
            page_count=len(res.paragraphs) + len(res.table_rows),
            evidence_records=records,
            warnings=res.warnings,
            metadata={
                "docx_metadata": res.metadata,
                "headers_and_footers": res.headers_and_footers,
            },
        )

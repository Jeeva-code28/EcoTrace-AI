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
    # Environmental
    ("Scope 1 GHG emissions", "Environmental", re.compile(r"\bscope\s*1\b", re.I)),
    ("Scope 2 GHG emissions", "Environmental", re.compile(r"\bscope\s*2\b", re.I)),
    ("Scope 3 GHG emissions", "Environmental", re.compile(r"\bscope\s*3\b", re.I)),
    ("Greenhouse gas emissions intensity", "Environmental", re.compile(r"\b(?:ghg|emissions?)\s+intensity\b", re.I)),
    ("Renewable energy", "Environmental", re.compile(r"\brenewable\s+(?:energy|electricity)|solar|wind\s+power|onsite\s+solar\b", re.I)),
    ("Electricity consumption", "Environmental", re.compile(r"\b(?:purchased\s+)?electricity|purchased\s+power|grid\s+power\b", re.I)),
    ("Total energy consumption", "Environmental", re.compile(r"\benergy\s+consumption|total\s+energy|fuel\s+consumption|diesel|natural\s+gas\b", re.I)),
    ("Water recycled or reused", "Environmental", re.compile(r"\bwastewater|water\s+recycl|water\s+reus|zero\s+liquid\s+discharge|zld\b", re.I)),
    ("Total water withdrawal", "Environmental", re.compile(r"\bwater\s+withdrawal|freshwater\s+withdrawal|groundwater|surface\s+water\b", re.I)),
    ("Total water consumption", "Environmental", re.compile(r"\bwater\s+consumption|total\s+water\s+consumed\b", re.I)),
    ("Total water discharge", "Environmental", re.compile(r"\bwater\s+discharge|effluent\s+discharge\b", re.I)),
    ("Waste generated", "Environmental", re.compile(r"\bhazardous\s+waste|non-hazardous\s+waste|waste\s+generated|e-waste|waste\s+recycl\b", re.I)),
    # Governance (checked alongside board/corporate context to avoid misclassifying board diversity as Social)
    ("Women on the board", "Governance", re.compile(r"\b(?:board\b.{0,60}\bwomen|\bwomen\b.{0,30}\bboard|board\s+diversity)\b", re.I)),
    ("Independent directors on the board", "Governance", re.compile(r"\bindependent\s+directors?\b", re.I)),
    ("Suppliers assessed for ESG risks", "Governance", re.compile(r"\bsuppliers?\b.{0,50}\b(?:esg|climate|assessment|assessed|engaged|spend|code\s+of\s+conduct)\b", re.I)),
    ("Personal data breaches", "Governance", re.compile(r"\bdata\s+privacy|personal\s+data|binding\s+corporate\s+rules|bcr\b", re.I)),
    ("Cybersecurity incidents", "Governance", re.compile(r"\bcybersecurity|information\s+security|information\s+management\b", re.I)),
    ("Whistleblower reports received", "Governance", re.compile(r"\bwhistleblower|grievance\s+redressal\b", re.I)),
    ("Employees completing business ethics training", "Governance", re.compile(r"\bethics|ethical|anti-bribery|anti-corruption|code\s+of\s+conduct\b", re.I)),
    ("Regulatory fines and penalties", "Governance", re.compile(r"\bregulatory\s+fines?|penalt(?:y|ies)|non-compliance|violation\b", re.I)),
    ("Board governance & oversight", "Governance", re.compile(r"\b(board\s+of\s+directors|board\s+oversight|corporate\s+governance|esg\s+committee|esg\s+governance|risk\s+management|audit\s+committee)\b", re.I)),
    # Social
    ("Occupational health & safety", "Social", re.compile(r"\bltifr|lost\s+time\s+injury|fatalit|safety\s+training|recordable\s+injur\b", re.I)),
    ("Total employee training hours", "Social", re.compile(r"\btraining\s+hours|skill\s+upgradation|digital\s+skilling|learning\s+hours\b", re.I)),
    ("Workforce diversity", "Social", re.compile(r"\b(?:workforce|employees?|headcount)\b.{0,50}\b(?:women|female|gender|diversity|inclusion|differently\s+abled)\b|\bwomen\s+in\s+workforce\b", re.I)),
    ("Total number of employees", "Social", re.compile(r"\b(?:total\s+employees|workforce\s+headcount|permanent\s+employees|employee\s+turnover|attrition)\b", re.I)),
)

_RUNNING_HEADER_LINE_PATTERN = re.compile(
    r"^\s*(?:\d{1,4}\s*\|\s*External\s+Document.*|External\s+Document\s*©.*|(?:Page\s*)?\d{1,4})\s*$",
    re.IGNORECASE,
)
_YEAR_RANGE_PATTERN = re.compile(r"\b(?:FY\s*)?(?:19|20)\d{2}\s*[-–/]\s*\d{2,4}\b", re.IGNORECASE)
_SCOPE_LABEL_PATTERN = re.compile(r"\bscope\s*[123]\b", re.IGNORECASE)
_ORDINAL_OR_COPYRIGHT_PATTERN = re.compile(r"(?:©\s*(?:19|20)\d{2}|\b\d+(?:st|nd|rd|th)\b|\bVision\s+(?:19|20)\d{2}\b)", re.IGNORECASE)

_NUMBER_UNIT_PATTERN = re.compile(
    r"(?<![\d.])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
    r"(?:("
    r"tco2e\s*/\s*(?:inr\s*crore|crore|fte|mwh|revenue|unit)"
    r"|tco2e\s+per\s+(?:inr\s*crore|crore|fte|mwh|unit)"
    r"|\b(?:tco2e|kgco2e|mtco2e|mwh|kwh|gwh|gj|tj|mj|kl|ml|m3|litres|liters|tonnes|mt|kg|inr|usd|eur|hours|fte|passenger-km|pkm)\b"
    r"|%"
    r"))?",
    re.IGNORECASE,
)
_QUANT_CONTEXT_NOUNS = re.compile(
    r"^\s*(?:employees|workers|directors|board\s+members|suppliers|sites|facilities|incidents|fatalities|injuries|reports|breaches|audits|crore|million|billion)\b",
    re.IGNORECASE,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strip_running_page_noise(text: str) -> str:
    """Remove PDF running headers/footers (e.g. '60 | External Document © 2025...') before numeric parsing."""
    kept_lines: list[str] = []
    for raw_line in (text or "").splitlines():
        if _RUNNING_HEADER_LINE_PATTERN.match(raw_line):
            continue
        # Strip inline footer fragment like '60 | External Document © 2025 Infosys Limited'
        cleaned_line = re.sub(
            r"\b\d{1,4}\s*\|\s*External\s+Document\b.*$", "", raw_line, flags=re.IGNORECASE
        ).strip()
        if cleaned_line:
            kept_lines.append(cleaned_line)
    return "\n".join(kept_lines)


def _infer_metric_and_category(text: str) -> tuple[str | None, str | None]:
    """Select the primary ESG metric using contextual specificity & match count."""
    cleaned = _strip_running_page_noise(text)
    if not cleaned:
        return None, None
    has_board_context = bool(re.search(r"\b(?:board\s+of\s+directors|corporate\s+governance|esg\s+committee|our\s+board)\b", cleaned, re.I))

    best: tuple[float, int, str, str] | None = None
    for metric_name, category, pattern in _METRIC_RULES:
        matches = list(pattern.finditer(cleaned))
        if not matches:
            continue
        score = float(len(matches))
        if category == "Governance" and has_board_context:
            score += 1.5
        if metric_name == "Women on the board" and has_board_context:
            score += 2.0
        if metric_name == "Workforce diversity" and has_board_context and "workforce" not in cleaned.lower():
            score -= 2.0
        if score <= 0:
            continue
        candidate = (score, -matches[0].start(), metric_name, category)
        if best is None or candidate > best:
            best = candidate
    if best:
        return best[2], best[3]
    return None, None


def _classify_value_kind(value_raw: str | None, unit: str | None) -> str:
    """Distinguish percentages, ratios/intensities, currencies, counts, and absolute quantities."""
    if not value_raw:
        return "narrative_only"
    u = (unit or "").strip().lower()
    if u == "%":
        return "percentage"
    if "/" in u or " per " in u:
        return "ratio"
    if u in {"inr", "usd", "eur"}:
        return "currency"
    if u in {"employees", "workers", "directors", "board members", "suppliers", "sites", "facilities", "incidents", "fatalities", "injuries", "reports", "breaches", "audits"}:
        return "count"
    if u:
        return "absolute_quantity"
    return "untyped_number"


def _extract_numeric_and_unit(text: str) -> tuple[str | None, str | None, str | None]:
    """Extract first plausible value_raw, normalized numeric string, and unit without mutating source."""
    cleaned_text = _strip_running_page_noise(text)
    cleaned_text = _ORDINAL_OR_COPYRIGHT_PATTERN.sub(" ", cleaned_text)
    cleaned_text = _SCOPE_LABEL_PATTERN.sub(" ", _YEAR_RANGE_PATTERN.sub(" ", cleaned_text))
    cleaned_text = re.sub(r"\s*\|\s*", " ", cleaned_text)
    for match in _NUMBER_UNIT_PATTERN.finditer(cleaned_text):
        num_raw = match.group(1)
        unit = match.group(2)
        cleaned_num = num_raw.replace(",", "")
        # Skip plain 4-digit years like 2022/2023/2024 or standalone section/page numbers without unit or count noun
        if unit is None:
            if re.fullmatch(r"(?:19|20)\d{2}", cleaned_num):
                continue
            tail = cleaned_text[match.end() :]
            noun_match = _QUANT_CONTEXT_NOUNS.match(tail)
            if noun_match:
                return num_raw, cleaned_num, noun_match.group(0).strip().lower()
            continue
        return num_raw, cleaned_num, unit.strip()
    return None, None, None


def _compute_extraction_confidence(
    *,
    is_tabular_cell: bool,
    has_coordinates: bool,
    text_len: int,
    has_numeric: bool,
    has_unit: bool,
    is_uncached: bool = False,
    is_ocr_fallback: bool = False,
) -> float:
    """Compute deterministic provenance-backed confidence from structural extraction signals."""
    if is_uncached or is_ocr_fallback:
        return 0.35
    score = 0.55
    if is_tabular_cell:
        score += 0.20
    elif text_len >= 80:
        score += 0.15
    elif text_len >= 25:
        score += 0.08
    if has_coordinates:
        score += 0.10
    if has_numeric and has_unit:
        score += 0.12
    elif has_numeric:
        score += 0.05
    return round(min(0.98, max(0.25, score)), 2)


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
        infer_numeric: bool = True,
    ) -> EvidenceRecord:
        inferred_metric, inferred_cat = _infer_metric_and_category(source_text)
        m_name = metric_name or inferred_metric
        m_cat = metric_category or inferred_cat or "General ESG"
        if value_raw is None and infer_numeric:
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
                v_raw, v_num, v_unit = _extract_numeric_and_unit(chunk)
                conf = _compute_extraction_confidence(
                    is_tabular_cell=False,
                    has_coordinates=True,
                    text_len=len(chunk),
                    has_numeric=v_num is not None,
                    has_unit=v_unit is not None,
                )
                records.append(
                    self._make_evidence(
                        doc,
                        source_text=chunk,
                        extraction_method=page.extraction_method,
                        confidence=conf,
                        seen_hashes=seen_hashes,
                        now_iso=now_iso,
                        page_number=page.page_number,
                        value_raw=v_raw,
                        value_numeric=v_num,
                        unit=v_unit,
                        infer_numeric=False,
                    )
                )
            for row_idx, trow in enumerate(page.table_rows, start=1):
                v_raw, v_num, v_unit = _extract_numeric_and_unit(trow)
                conf = _compute_extraction_confidence(
                    is_tabular_cell=True,
                    has_coordinates=True,
                    text_len=len(trow),
                    has_numeric=v_num is not None,
                    has_unit=v_unit is not None,
                )
                records.append(
                    self._make_evidence(
                        doc,
                        source_text=trow,
                        extraction_method="pypdf_table_row",
                        confidence=conf,
                        seen_hashes=seen_hashes,
                        now_iso=now_iso,
                        page_number=page.page_number,
                        cell_reference=f"Table Row {row_idx}",
                        value_raw=v_raw,
                        value_numeric=v_num,
                        unit=v_unit,
                        infer_numeric=False,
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
            cells_by_row: dict[int, list[Any]] = {}
            for c in sheet.cells:
                cells_by_row.setdefault(c.row_index, []).append(c)

            for cell in sheet.cells:
                # Skip pure header row text unless numeric or formula
                if cell.row_index == 1 and not cell.is_numeric and cell.formula is None:
                    continue
                # Skip pure row-label cells in col 1 when the row has numeric/formula value cells
                if cell.col_index == 1 and cell.row_index in rows_with_numeric and not cell.is_numeric and cell.formula is None:
                    continue
                # Skip pure unit-descriptor cells (e.g. Column: Unit | Value: MWh) when row has numeric/formula cells
                if (
                    cell.row_index in rows_with_numeric
                    and not cell.is_numeric
                    and cell.formula is None
                    and (cell.column_header or "").strip().lower() in {"unit", "units", "uom"}
                ):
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
                is_uncached = cell.formula_status == "UNCACHED_FORMULA_VALUE"
                confidence = _compute_extraction_confidence(
                    is_tabular_cell=True,
                    has_coordinates=True,
                    text_len=len(source_text),
                    has_numeric=num_str is not None,
                    has_unit=cell.detected_unit is not None,
                    is_uncached=is_uncached,
                )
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

            # Preserve full row-column relationship summary for multi-column data rows
            for r_idx, row_cells in sorted(cells_by_row.items()):
                if r_idx == 1 or len(row_cells) < 2:
                    continue
                row_summary_parts = [f"Sheet: {sheet.sheet_name} ({sheet.sheet_state}) | Row {r_idx}"]
                for rc in row_cells:
                    hdr = rc.column_header or f"Col{rc.col_index}"
                    val = rc.cached_value if (rc.formula is not None and rc.cached_value is not None) else rc.raw_value
                    row_summary_parts.append(f"{hdr}: {val}")
                row_text = " | ".join(row_summary_parts)
                row_conf = _compute_extraction_confidence(
                    is_tabular_cell=True,
                    has_coordinates=True,
                    text_len=len(row_text),
                    has_numeric=False,
                    has_unit=False,
                )
                records.append(
                    self._make_evidence(
                        doc,
                        source_text=row_text,
                        extraction_method="openpyxl_table_row",
                        confidence=row_conf,
                        seen_hashes=seen_hashes,
                        now_iso=now_iso,
                        sheet_name=sheet.sheet_name,
                        cell_reference=f"Row {r_idx}",
                        value_raw=None,
                        value_numeric=None,
                        unit=None,
                        infer_numeric=False,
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
            v_raw, v_num, v_unit = _extract_numeric_and_unit(para.text)
            conf = _compute_extraction_confidence(
                is_tabular_cell=False,
                has_coordinates=True,
                text_len=len(para.text),
                has_numeric=v_num is not None,
                has_unit=v_unit is not None,
            )
            records.append(
                self._make_evidence(
                    doc,
                    source_text=para.text,
                    extraction_method="python_docx_paragraph",
                    confidence=conf,
                    seen_hashes=seen_hashes,
                    now_iso=now_iso,
                    cell_reference=f"Paragraph {para.index}",
                    value_raw=v_raw,
                    value_numeric=v_num,
                    unit=v_unit,
                    infer_numeric=False,
                )
            )
        for row in res.table_rows:
            if row.row_index == 1 and not any(any(ch.isdigit() for ch in c) for c in row.cells):
                continue
            col_pairs = [
                f"{row.headers[i]}: {row.cells[i]}"
                for i in range(min(len(row.headers), len(row.cells)))
                if row.headers[i] and row.cells[i]
            ]
            enriched_text = f"{row.row_text} | ({'; '.join(col_pairs)})" if col_pairs else row.row_text
            v_raw, v_num, v_unit = _extract_numeric_and_unit(row.row_text)
            conf = _compute_extraction_confidence(
                is_tabular_cell=True,
                has_coordinates=True,
                text_len=len(enriched_text),
                has_numeric=v_num is not None,
                has_unit=v_unit is not None,
            )
            records.append(
                self._make_evidence(
                    doc,
                    source_text=enriched_text,
                    extraction_method="python_docx_table",
                    confidence=conf,
                    seen_hashes=seen_hashes,
                    now_iso=now_iso,
                    cell_reference=row.cell_reference,
                    value_raw=v_raw,
                    value_numeric=v_num,
                    unit=v_unit,
                    infer_numeric=False,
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

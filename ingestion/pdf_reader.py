"""Lightweight PDF extraction using pypdf with page provenance and scanned-page detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from core.exceptions import ExtractionError
from ingestion.ocr_service import OCRService

MIN_DIGITAL_TEXT_CHARS = 30


@dataclass
class PDFPageContent:
    """Extracted content and diagnostics for a single PDF page."""

    page_number: int
    text: str
    char_count: int
    has_digital_text: bool
    table_rows: list[str] = field(default_factory=list)
    extraction_method: str = "pypdf_digital"
    status: str = "EXTRACTED"
    warning: str | None = None


@dataclass
class PDFExtractionResult:
    """Complete structured output from reading a PDF document."""

    file_path: Path
    page_count: int
    metadata: dict[str, Any]
    has_any_digital_text: bool
    pages: list[PDFPageContent]
    unreadable_pages: list[int]
    warnings: list[str] = field(default_factory=list)


def _extract_table_like_rows(page_text: str) -> list[str]:
    """Identify lines that look like structured tabular ESG rows (multi-column or pipe-delimited)."""
    rows: list[str] = []
    for raw_line in page_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        has_columns = bool(re.search(r"\s{2,}|\t|\|", line))
        has_number = bool(re.search(r"\d", line))
        if has_columns and has_number:
            rows.append(line)
    return rows


def extract_pdf(file_path: Path, ocr_service: OCRService | None = None) -> PDFExtractionResult:
    """Extract page-level text, metadata, and table-like rows from a PDF file."""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise ExtractionError(f"PDF file not found: {path}")

    ocr = ocr_service or OCRService()
    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        raise ExtractionError(f"Failed to parse PDF '{path.name}': {exc}") from exc

    raw_meta = reader.metadata or {}
    metadata: dict[str, Any] = {
        key.lstrip("/"): str(val) for key, val in raw_meta.items() if val is not None
    }
    page_count = len(reader.pages)
    warnings: list[str] = []

    if page_count == 0:
        warnings.append("PDF contains 0 pages.")
        return PDFExtractionResult(
            file_path=path,
            page_count=0,
            metadata=metadata,
            has_any_digital_text=False,
            pages=[],
            unreadable_pages=[],
            warnings=warnings,
        )

    pages: list[PDFPageContent] = []
    unreadable_pages: list[int] = []

    for idx, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception as exc:
            unreadable_pages.append(idx)
            msg = f"Page {idx} text extraction error: {type(exc).__name__}"
            warnings.append(msg)
            pages.append(
                PDFPageContent(
                    page_number=idx,
                    text="",
                    char_count=0,
                    has_digital_text=False,
                    extraction_method="pypdf_error",
                    status="UNREADABLE_PAGE",
                    warning=msg,
                )
            )
            continue

        char_count = len(text)
        has_digital = char_count >= MIN_DIGITAL_TEXT_CHARS
        if has_digital:
            pages.append(
                PDFPageContent(
                    page_number=idx,
                    text=text,
                    char_count=char_count,
                    has_digital_text=True,
                    table_rows=_extract_table_like_rows(text),
                    extraction_method="pypdf_digital",
                    status="EXTRACTED",
                )
            )
        else:
            unreadable_pages.append(idx)
            ocr_res = ocr.report_scanned_pdf_page(idx)
            if ocr_res.warning:
                warnings.append(ocr_res.warning)
            pages.append(
                PDFPageContent(
                    page_number=idx,
                    text=text,
                    char_count=char_count,
                    has_digital_text=False,
                    table_rows=[],
                    extraction_method=ocr_res.method,
                    status="UNREADABLE_SCANNED_PAGE",
                    warning=ocr_res.warning,
                )
            )

    has_any_digital = any(p.has_digital_text for p in pages)
    if not has_any_digital:
        warnings.append("No usable digital text found in PDF.")

    return PDFExtractionResult(
        file_path=path,
        page_count=page_count,
        metadata=metadata,
        has_any_digital_text=has_any_digital,
        pages=pages,
        unreadable_pages=unreadable_pages,
        warnings=warnings,
    )

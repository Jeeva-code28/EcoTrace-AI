"""Word (.docx) extraction using python-docx for paragraphs, tables, and headers/footers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docx import Document

from core.exceptions import ExtractionError


@dataclass
class DocxParagraphRecord:
    index: int
    style: str
    text: str


@dataclass
class DocxTableRowRecord:
    table_index: int
    row_index: int
    cell_reference: str
    headers: list[str]
    cells: list[str]
    row_text: str


@dataclass
class DocxExtractionResult:
    file_path: Path
    metadata: dict[str, Any]
    headers_and_footers: list[str]
    paragraphs: list[DocxParagraphRecord]
    table_rows: list[DocxTableRowRecord]
    warnings: list[str] = field(default_factory=list)


def extract_word(file_path: Path) -> DocxExtractionResult:
    """Extract paragraphs, structured tables, headers/footers, and metadata from a DOCX file."""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise ExtractionError(f"Word file not found: {path}")

    try:
        doc = Document(str(path))
    except Exception as exc:
        raise ExtractionError(f"Failed to parse Word document '{path.name}': {exc}") from exc

    props = doc.core_properties
    metadata: dict[str, Any] = {
        "title": props.title or "",
        "author": props.author or "",
        "subject": props.subject or "",
        "created": str(props.created) if props.created else "",
        "modified": str(props.modified) if props.modified else "",
    }

    hf_seen: set[str] = set()
    headers_and_footers: list[str] = []
    for section in doc.sections:
        for container in (section.header, section.footer):
            for p in container.paragraphs:
                txt = (p.text or "").strip()
                if txt and txt not in hf_seen:
                    hf_seen.add(txt)
                    headers_and_footers.append(txt)

    paragraphs: list[DocxParagraphRecord] = []
    for idx, para in enumerate(doc.paragraphs, start=1):
        txt = (para.text or "").strip()
        if txt:
            style_name = para.style.name if para.style else "Normal"
            paragraphs.append(DocxParagraphRecord(index=idx, style=style_name, text=txt))

    table_rows: list[DocxTableRowRecord] = []
    for t_idx, table in enumerate(doc.tables, start=1):
        headers: list[str] = []
        for r_idx, row in enumerate(table.rows, start=1):
            cell_texts = [" ".join((c.text or "").split()) for c in row.cells]
            if r_idx == 1:
                headers = cell_texts
            joined = " | ".join(cell_texts)
            if any(cell_texts):
                table_rows.append(
                    DocxTableRowRecord(
                        table_index=t_idx,
                        row_index=r_idx,
                        cell_reference=f"Table {t_idx}, Row {r_idx}",
                        headers=headers,
                        cells=cell_texts,
                        row_text=joined,
                    )
                )

    warnings: list[str] = []
    if not paragraphs and not table_rows:
        warnings.append("Word document contains no extractable paragraphs or table rows.")

    return DocxExtractionResult(
        file_path=path,
        metadata=metadata,
        headers_and_footers=headers_and_footers,
        paragraphs=paragraphs,
        table_rows=table_rows,
        warnings=warnings,
    )

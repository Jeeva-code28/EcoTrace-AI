"""Stage 2 acceptance tests for PDF, Excel, Word, OCR fallback, and edge cases."""

from __future__ import annotations

from pathlib import Path
import openpyxl
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import ContentStream, NameObject
import pytest

from core.exceptions import ExtractionError
from ingestion.excel_reader import extract_excel
from ingestion.pdf_reader import extract_pdf
from ingestion.word_reader import extract_word

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REAL_ASSIGNMENT_PDF = PROJECT_ROOT / "reference" / "ESG_Assignment_Task- Impactree.ai.pdf"


def _create_text_pdf(path: Path, pages_text: list[str]) -> Path:
    """Create a minimal valid PDF with selectable digital text using pypdf."""
    writer = PdfWriter()
    for text in pages_text:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            # Add basic Helvetica font resource and BT/ET text stream
            font_dict = {
                NameObject("/F1"): writer._add_object(
                    {
                        NameObject("/Type"): NameObject("/Font"),
                        NameObject("/Subtype"): NameObject("/Type1"),
                        NameObject("/BaseFont"): NameObject("/Helvetica"),
                    }
                    if False
                    else __import__("pypdf.generic", fromlist=["DictionaryObject"]).DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    )
                )
            }
            from pypdf.generic import DictionaryObject

            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(font_dict)})
            safe_txt = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream = ContentStream(None, writer)
            stream._data = f"BT /F1 12 Tf 72 720 Td ({safe_txt}) Tj ET".encode("latin-1")
            page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as handle:
        writer.write(handle)
    return path


def test_real_reference_pdf_page_references() -> None:
    assert REAL_ASSIGNMENT_PDF.exists()
    res = extract_pdf(REAL_ASSIGNMENT_PDF)
    assert res.page_count == 3
    assert res.has_any_digital_text is True
    assert [p.page_number for p in res.pages] == [1, 2, 3]
    assert "ESG Sustainability Intelligence Platform" in res.pages[0].text
    assert "Multi-Agent Platform" in res.pages[1].text


def test_empty_pdf_and_scanned_page_handling(tmp_path: Path) -> None:
    # 0-page empty PDF
    empty_pdf = tmp_path / "empty.pdf"
    writer = PdfWriter()
    with empty_pdf.open("wb") as f:
        writer.write(f)
    empty_res = extract_pdf(empty_pdf)
    assert empty_res.page_count == 0
    assert empty_res.has_any_digital_text is False
    assert empty_res.warnings

    # Blank / scanned-like PDF page (no digital text) + digital page
    mixed_pdf = _create_text_pdf(
        tmp_path / "mixed.pdf",
        ["", "Scope 1 GHG emissions reported as 450 tCO2e for FY 2024 across Chennai facility."],
    )
    mixed_res = extract_pdf(mixed_pdf)
    assert mixed_res.page_count == 2
    assert mixed_res.pages[0].status == "UNREADABLE_SCANNED_PAGE"
    assert mixed_res.pages[0].has_digital_text is False
    assert 1 in mixed_res.unreadable_pages
    assert mixed_res.pages[1].status == "EXTRACTED"
    assert mixed_res.pages[1].page_number == 2


def test_excel_sheets_hidden_merged_and_formulas(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "esg_workbook.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Energy_Data"
    ws1.append(["Metric", "FY2024", "Unit"])
    ws1.append(["Purchased Electricity", 1500, "MWh"])
    ws1.append(["Captive Solar", 300, "MWh"])
    ws1.append(["Total Electricity", "=SUM(B2:B3)", "MWh"])
    ws1.merge_cells("D1:E1")
    ws1["D1"] = "Verified Boundary"

    ws_hidden = wb.create_sheet("Hidden_Scope1")
    ws_hidden.sheet_state = "hidden"
    ws_hidden.append(["Fuel", "Quantity", "Unit"])
    ws_hidden.append(["Diesel Generator", 12000, "litres"])
    wb.save(xlsx_path)

    res = extract_excel(xlsx_path)
    assert res.sheet_count == 2
    assert "Hidden_Scope1" in res.hidden_sheets
    assert "Energy_Data!B4" in res.uncached_formula_cells

    energy_sheet = res.sheets[0]
    formula_cells = [c for c in energy_sheet.cells if c.cell_reference == "B4"]
    assert len(formula_cells) == 1
    assert formula_cells[0].formula == "=SUM(B2:B3)"
    assert formula_cells[0].formula_status == "UNCACHED_FORMULA_VALUE"

    merged_cells = [c for c in energy_sheet.cells if c.cell_reference == "E1"]
    assert len(merged_cells) == 1
    assert merged_cells[0].is_merged is True
    assert merged_cells[0].raw_value == "Verified Boundary"

    hidden_sheet = res.sheets[1]
    assert hidden_sheet.is_hidden is True
    assert any(c.cell_reference == "B2" and c.raw_value == 12000 for c in hidden_sheet.cells)


def test_docx_tables_paragraphs_and_headers(tmp_path: Path) -> None:
    docx_path = tmp_path / "esg_memo.docx"
    doc = Document()
    doc.core_properties.title = "FY24 ESG Summary"
    doc.sections[0].header.paragraphs[0].text = "Acme Sustainability Disclosure"
    doc.add_paragraph("Total Scope 2 market-based emissions were 820 tCO2e in FY 2024.")
    table = doc.add_table(rows=2, cols=3)
    table.rows[0].cells[0].text = "Metric"
    table.rows[0].cells[1].text = "Value"
    table.rows[0].cells[2].text = "Unit"
    table.rows[1].cells[0].text = "Water withdrawal"
    table.rows[1].cells[1].text = "45000"
    table.rows[1].cells[2].text = "KL"
    doc.save(docx_path)

    res = extract_word(docx_path)
    assert res.metadata["title"] == "FY24 ESG Summary"
    assert "Acme Sustainability Disclosure" in res.headers_and_footers
    assert any("820 tCO2e" in p.text for p in res.paragraphs)
    assert len(res.table_rows) == 2
    assert res.table_rows[1].cell_reference == "Table 1, Row 2"
    assert "Water withdrawal | 45000 | KL" == res.table_rows[1].row_text


def test_missing_documents_raise_extraction_error(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError):
        extract_pdf(tmp_path / "does_not_exist.pdf")
    with pytest.raises(ExtractionError):
        extract_excel(tmp_path / "does_not_exist.xlsx")
    with pytest.raises(ExtractionError):
        extract_word(tmp_path / "does_not_exist.docx")


def test_excel_percentage_unit_detection(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "pct_test.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Metric", "Share (%)"])
    ws.append(["Renewable Share", "42%"])
    wb.save(xlsx_path)

    res = extract_excel(xlsx_path)
    val_cells = [c for c in res.sheets[0].cells if c.cell_reference == "B2"]
    assert len(val_cells) == 1
    assert val_cells[0].detected_unit == "%"

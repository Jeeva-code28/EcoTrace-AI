"""Stage 2 integration tests: upload validation, duplicate detection, SQLite persistence, and Evidence Viewer."""

from __future__ import annotations

from pathlib import Path
import openpyxl
from docx import Document
import pytest

from core.config import Settings
from core.exceptions import DuplicateDocumentError, ExtractionError
from database import DatabaseManager, EcoTraceRepository
from services import DocumentService, EvidenceService

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REAL_ASSIGNMENT_PDF = PROJECT_ROOT / "reference" / "ESG_Assignment_Task- Impactree.ai.pdf"


def test_end_to_end_document_ingestion_and_evidence_viewer(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        DATABASE_PATH=str(tmp_path / "stage2.db"),
        FASTEMBED_CACHE_PATH=str(tmp_path / "model_cache"),
    )
    # Override uploads_dir inside tmp_path via monkeypatching PROJECT_ROOT or testing directly
    # Note: settings.uploads_dir points to PROJECT_ROOT/data/uploads; ensure clean temp isolation
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    # Point DocumentService uploads cleanly to tmp_path via subclass/settings override
    settings.ensure_runtime_directories()
    doc_service = DocumentService(settings, repo)
    ev_service = EvidenceService(repo)

    # 1. Ingest real PDF
    pdf_bytes = REAL_ASSIGNMENT_PDF.read_bytes()
    pdf_summary = doc_service.ingest_bytes(
        "Impactree_Brief_Test.pdf",
        pdf_bytes,
        company="Impactree",
        reporting_year="2026",
        reporting_period="FY 2026",
    )
    assert pdf_summary.extraction_status == "EXTRACTED"
    assert pdf_summary.evidence_count >= 3

    # 2. Duplicate detection on identical bytes
    with pytest.raises(DuplicateDocumentError):
        doc_service.ingest_bytes("Impactree_Brief_Duplicate.pdf", pdf_bytes)

    # 3. Missing local file handling
    with pytest.raises(ExtractionError):
        doc_service.ingest_local_file(tmp_path / "missing_file.pdf")

    # 4. Ingest real Excel with hidden sheet & formula
    xlsx_path = tmp_path / "metrics.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Emissions"
    ws.append(["Metric", "Value", "Unit"])
    ws.append(["Scope 1 emissions", 240, "tCO2e"])
    ws.append(["Scope 2 emissions", "=B2*2", "tCO2e"])
    ws_h = wb.create_sheet("Hidden_Water")
    ws_h.sheet_state = "hidden"
    ws_h.append(["Metric", "Value", "Unit"])
    ws_h.append(["Water withdrawal", 15000, "KL"])
    wb.save(xlsx_path)

    xls_summary = doc_service.ingest_local_file(
        xlsx_path, company="DemoCo", reporting_year="2024", reporting_period="FY 2024"
    )
    assert xls_summary.extraction_status == "PARTIAL_WITH_WARNINGS"
    assert "Hidden_Water" in xls_summary.metadata["hidden_sheets"]
    assert xls_summary.evidence_count >= 4

    # 5. Ingest real Word DOCX
    docx_path = tmp_path / "policy.docx"
    docx = Document()
    tbl = docx.add_table(rows=2, cols=2)
    tbl.rows[0].cells[0].text = "Indicator"
    tbl.rows[0].cells[1].text = "Figure"
    tbl.rows[1].cells[0].text = "Women in workforce"
    tbl.rows[1].cells[1].text = "36%"
    docx.save(docx_path)

    docx_summary = doc_service.ingest_local_file(
        docx_path, company="DemoCo", reporting_year="2024"
    )
    assert docx_summary.extraction_status == "EXTRACTED"
    assert docx_summary.evidence_count >= 1

    # 6. Verify Evidence Viewer provenance
    xls_views = ev_service.list_evidence_views(document_id=xls_summary.document.document_id)
    assert any(v.sheet_name == "Hidden_Water" and v.cell_reference == "B2" for v in xls_views)
    one_view = ev_service.get_evidence_view(xls_views[0].evidence_id)
    assert one_view is not None
    assert one_view.source_document == "metrics.xlsx"
    assert one_view.extraction_method.startswith("openpyxl_")

    # Clean up uploaded test files created in data/uploads
    for summary in (pdf_summary, xls_summary, docx_summary):
        Path(summary.document.file_path).unlink(missing_ok=True)

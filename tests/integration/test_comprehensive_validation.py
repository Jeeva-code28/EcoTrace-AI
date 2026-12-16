"""Comprehensive Phase 1-8 validation tests covering extraction, 100-metric mapping, RAG, calc, conflicts, 12 agents & telemetry."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import openpyxl
from docx import Document as DocxDocument
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DictionaryObject, NameObject

from agents import AgentContext, AgentStatus, build_default_registry
from core.config import PROJECT_ROOT, Settings
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import DocumentRecord, EvidenceRecord
from ingestion.document_processor import (
    DocumentProcessor,
    _classify_value_kind,
    _extract_numeric_and_unit,
    _infer_metric_and_category,
)
from retrieval import HybridRetriever, RetrievalFilters, SemanticQuestionMapper
from services import CalculationService, DocumentService, QuestionnaireService, ReportService, WorkflowService
from services.benchmark_service import BenchmarkService
from verification import VerificationService, classify_evidence_pair


def _make_settings(tmp_path: Path, name: str = "val.db") -> tuple[Settings, DatabaseManager, EcoTraceRepository]:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        ENABLE_WEB_SEARCH=False,
        ENVIRONMENT="development",
        ENABLE_FAULT_INJECTION=True,
        DATABASE_PATH=str(tmp_path / name),
        FASTEMBED_CACHE_PATH=str(PROJECT_ROOT / "data" / "processed" / "model_cache"),
        UPLOADS_DIR=str(tmp_path / "uploads"),
        REPORTS_DIR=str(tmp_path / "reports"),
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)
    return settings, db, repo


def _create_pdf(path: Path, pages_lines: list[list[str]]) -> Path:
    writer = PdfWriter()
    for lines in pages_lines:
        page = writer.add_blank_page(width=612, height=792)
        font_dict = {
            NameObject("/F1"): writer._add_object(
                DictionaryObject(
                    {
                        NameObject("/Type"): NameObject("/Font"),
                        NameObject("/Subtype"): NameObject("/Type1"),
                        NameObject("/BaseFont"): NameObject("/Helvetica"),
                    }
                )
            )
        }
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(font_dict)})
        ops = ["BT /F1 11 Tf"]
        y = 740
        for line in lines:
            safe_txt = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"1 0 0 1 54 {y} Tm ({safe_txt}) Tj")
            y -= 16
        ops.append("ET")
        stream = ContentStream(None, writer)
        stream._data = "\n".join(ops).encode("latin-1")
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as handle:
        writer.write(handle)
    return path


def test_phase1_extraction_noise_suppression_units_and_classification(tmp_path: Path) -> None:
    # 1. PDF running header page numbers must NEVER be extracted as ESG values; board diversity stays Governance
    pdf_path = _create_pdf(
        tmp_path / "gov_sample.pdf",
        [
            [
                "59 | External Document © 2025 DemoCorp",
                "Performance on Governance Goals",
                "Corporate governance: Our Board is represented by 22.22% women leaders.",
                "Conducted ESG assessment of 800 suppliers across global operations.",
            ],
            [
                "60 | External Document © 2025 DemoCorp",
                "Corporate governance: Board ESG Committee oversees climate goals.",
                "Intensity was 0.48 tCO2e/INR crore across reporting boundary.",
            ],
        ],
    )
    doc_rec = DocumentRecord(
        document_id="doc_p1_pdf",
        filename="gov_sample.pdf",
        original_filename="gov_sample.pdf",
        file_extension=".pdf",
        file_path=str(pdf_path),
        file_size_bytes=pdf_path.stat().st_size,
        file_hash=compute_sha256_bytes(pdf_path.read_bytes()),
        company="DemoCorp",
        reporting_year="2025",
        reporting_period="FY 2024-25",
    )
    proc = DocumentProcessor().process(doc_rec, pdf_path)
    assert proc.extraction_status == "EXTRACTED"
    p1_ev = [e for e in proc.evidence_records if e.page_number == 1]
    p2_ev = [e for e in proc.evidence_records if e.page_number == 2]
    assert p1_ev and p2_ev
    # Page numbers 59 / 60 must NOT appear as extracted ESG values
    assert all(e.value_numeric not in {"59", "60", "2025"} for e in proc.evidence_records)
    # Page 1 classifies as Governance (Women on the board), NOT Social Workforce diversity
    assert p1_ev[0].metric_category == "Governance"
    assert p1_ev[0].metric_name == "Women on the board"
    assert p1_ev[0].value_numeric == "22.22"
    assert p1_ev[0].unit == "%"
    assert _classify_value_kind(p1_ev[0].value_raw, p1_ev[0].unit) == "percentage"

    # Ratio / intensity extraction
    v_raw, v_num, v_unit = _extract_numeric_and_unit("Emissions intensity was 0.48 tCO2e/INR crore in FY 2025.")
    assert v_num == "0.48"
    assert _classify_value_kind(v_raw, v_unit) == "ratio"

    # 2. Excel preserves row-column context, skips pure unit cells as standalone metrics, flags uncached formulas
    xlsx_path = tmp_path / "activity.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Energy"
    ws.append(["Metric", "Value", "Unit"])
    ws.append(["Purchased electricity consumption", 12000, "MWh"])
    ws.append(["Total electricity", "=B2*1.1", "MWh"])
    wb.save(xlsx_path)

    xls_doc = doc_rec.model_copy(
        update={
            "document_id": "doc_p1_xls",
            "filename": "activity.xlsx",
            "original_filename": "activity.xlsx",
            "file_extension": ".xlsx",
            "file_path": str(xlsx_path),
            "file_hash": compute_sha256_bytes(xlsx_path.read_bytes()),
        }
    )
    xls_out = DocumentProcessor().process(xls_doc, xlsx_path)
    assert xls_out.extraction_status == "PARTIAL_WITH_WARNINGS"
    # Pure "Unit: MWh" cells must not be emitted as standalone metric values
    assert not any(e.cell_reference == "C2" for e in xls_out.evidence_records)
    b2 = next(e for e in xls_out.evidence_records if e.cell_reference == "B2")
    b3 = next(e for e in xls_out.evidence_records if e.cell_reference == "B3")
    row_rec = next(e for e in xls_out.evidence_records if e.extraction_method == "openpyxl_table_row" and e.cell_reference == "Row 2")
    assert "Purchased electricity consumption" in row_rec.source_text and "12000" in row_rec.source_text
    assert b2.extraction_confidence > b3.extraction_confidence  # deterministic structural confidence, never arbitrary flat constants

    # 3. DOCX table preserves column headers & row relationship
    docx_path = tmp_path / "social.docx"
    d = DocxDocument()
    tbl = d.add_table(rows=2, cols=3)
    tbl.rows[0].cells[0].text = "Metric"
    tbl.rows[0].cells[1].text = "Value"
    tbl.rows[0].cells[2].text = "Unit"
    tbl.rows[1].cells[0].text = "Total employee training hours"
    tbl.rows[1].cells[1].text = "450000"
    tbl.rows[1].cells[2].text = "hours"
    d.save(docx_path)
    d_doc = doc_rec.model_copy(
        update={
            "document_id": "doc_p1_docx",
            "filename": "social.docx",
            "original_filename": "social.docx",
            "file_extension": ".docx",
            "file_path": str(docx_path),
            "file_hash": compute_sha256_bytes(docx_path.read_bytes()),
        }
    )
    d_out = DocumentProcessor().process(d_doc, docx_path)
    tbl_ev = next(e for e in d_out.evidence_records if e.extraction_method == "python_docx_table")
    assert tbl_ev.metric_category == "Social"
    assert tbl_ev.value_numeric == "450000"
    assert tbl_ev.unit == "hours"
    assert "Metric: Total employee training hours" in tbl_ev.source_text


def test_phase2_all_100_metrics_esg_coverage_and_unmapped_guardrail() -> None:
    csv_path = PROJECT_ROOT / "reference" / "Impactree_ESG_Questionnaire_500_Rows_draft.csv"
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
    unique_by_metric: dict[str, dict[str, str]] = {}
    for r in rows:
        unique_by_metric.setdefault(r["metric_name"], r)
    assert len(unique_by_metric) == 100

    mapper = SemanticQuestionMapper(embeddings=None)
    mapped_by_cat = {"Environmental": 0, "Social": 0, "Governance": 0}
    ambiguous_count = 0
    for r in unique_by_metric.values():
        res = mapper.map_question(
            r["question_text"],
            expected_unit=r["expected_unit"],
            use_embeddings=False,
        )
        assert res.mapped_metric is not None, f"Failed to map metric '{r['metric_name']}'"
        assert res.mapped_category == r["category"]
        assert res.framework_indicator
        assert res.explanation
        mapped_by_cat[res.mapped_category] += 1
        if res.ambiguous:
            ambiguous_count += 1

    assert mapped_by_cat == {"Environmental": 40, "Social": 30, "Governance": 30}
    assert ambiguous_count == 0

    # Unsupported / unrelated non-ESG questions must NOT be forced into unrelated metrics
    for non_esg in (
        "Describe favorite office snacks in the cafeteria.",
        "What color is the lobby carpet?",
    ):
        unmapped = mapper.map_question(non_esg, use_embeddings=False)
        assert unmapped.mapped_metric is None
        assert unmapped.method == "unmapped"


def test_phase3_to_8_integrated_workflow_conflicts_and_telemetry(tmp_path: Path) -> None:
    settings, db, repo = _make_settings(tmp_path, "full_val.db")
    doc_svc = DocumentService(settings, repo)
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    wf_svc = WorkflowService(settings, db, repo)
    ver_svc = VerificationService(db, repo)
    bench_svc = BenchmarkService(settings, db, repo)

    # Ingest Governance PDF (with running page numbers that previously caused false-positive conflicts!) + Activity Excel
    gov_pdf = _create_pdf(
        tmp_path / "corp_gov.pdf",
        [
            [
                "59 | External Document © 2025 ValCorp",
                "Corporate governance: Board oversight of sustainability matters is led by the ESG Committee.",
                "Our Board has 25% women directors and 60% independent directors.",
            ],
            [
                "60 | External Document © 2025 ValCorp",
                "Ethics and integrity: Whistleblower reports received totaled 14 reports in FY 2024.",
                "Supplier ESG assessment covered 85% of critical suppliers.",
            ],
        ],
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Operations"
    ws.append(["Metric", "Value", "Unit"])
    ws.append(["Purchased electricity consumption", 1000, "MWh"])
    ws.append(["Diesel consumption", 4000, "litres"])
    xlsx_path = tmp_path / "ops_data.xlsx"
    wb.save(xlsx_path)

    doc_svc.ingest_local_file(gov_pdf, company="ValCorp", reporting_year="2024", reporting_period="FY 2024")
    doc_svc.ingest_local_file(xlsx_path, company="ValCorp", reporting_year="2024", reporting_period="FY 2024")

    # Import multi-pillar questionnaire (Env + Gov + unsupported Social item for strict abstention)
    q_csv = (
        "question_id,category,metric_name,question_text,expected_unit\n"
        "Q-E1,Environmental,Electricity consumption,What was purchased electricity consumption?,MWh\n"
        "Q-G1,Governance,Board oversight of sustainability matters,Who leads board oversight of sustainability matters?,description\n"
        "Q-G2,Governance,Whistleblower reports received,How many whistleblower reports were received?,reports\n"
        "Q-S1,Social,Work-related fatalities,How many work-related fatalities occurred?,fatalities\n"
    ).encode("utf-8")
    imp = q_svc.import_bytes("val_qnr.csv", q_csv, company="ValCorp", reporting_period="FY 2024")
    assert imp.imported_count == 4

    # Run full 12-agent workflow
    out = wf_svc.run_workflow(
        objective="Evaluate ValCorp FY 2024 ESG disclosures, emissions, BRSR compliance, and conflicts.",
        company="ValCorp",
        reporting_year="2024",
        reporting_period="FY 2024",
        questionnaire_id=imp.questionnaire_id,
        enable_semantic=False,
    )
    assert out.final_status == "COMPLETED"
    runs = wf_svc.get_agent_runs(out.workflow_run_id)
    assert len({r["agent_id"] for r in runs}) == 12

    # Check Governance answers were retrieved & Social unsupported item abstained
    ans_by_qid = {r["question_id"]: r for r in q_svc.get_questionnaire_answers(imp.questionnaire_id)}
    assert ans_by_qid["Q-E1"]["answer_status"] == "NEEDS_REVIEW"
    assert ans_by_qid["Q-G1"]["answer_status"] == "NEEDS_REVIEW"
    assert "ESG Committee" in ans_by_qid["Q-G1"]["answer_text"]
    assert ans_by_qid["Q-G2"]["answer_status"] == "NEEDS_REVIEW"
    assert ans_by_qid["Q-S1"]["answer_status"] == "INSUFFICIENT_EVIDENCE"

    # Check CalculationAgent executed Scope 1 & Scope 2 and VerificationAgent reproduced them
    calc_run = next(r for r in runs if r["agent_id"] == "calculation")
    ver_run = next(r for r in runs if r["agent_id"] == "verification")
    assert calc_run["status"] == "COMPLETED"
    assert "2 computed" in calc_run["output_reference"]
    assert "2/2 calculation(s) reproduced" in ver_run["output_reference"]

    # Zero false-positive conflicts from PDF page numbers or same-doc narrative percentages
    assert ver_svc.list_conflicts(company="ValCorp") == []

    # Approve Q-G1 and verify Phase 8 Validation Telemetry reports honest metrics
    ver_svc.approve_answer(
        answer_id=ans_by_qid["Q-G1"]["answer_id"],
        reviewer_name="ESG Controller",
        rationale="Verified against corporate governance filing.",
    )
    eval_summary = bench_svc.evaluate_ground_truth(questionnaire_id=imp.questionnaire_id, company="ValCorp")
    assert eval_summary.mapped_count == 4
    assert eval_summary.total_questions == 4
    assert eval_summary.answered_count == 3
    assert eval_summary.verified_count == 1
    assert eval_summary.unsupported_count == 1
    assert eval_summary.evidence_coverage_pct == 100.0
    assert eval_summary.validation_pass_rate_pct == 100.0
    assert eval_summary.calculation_validation_rate_pct == 100.0
    assert eval_summary.total_calculations == 2
    assert eval_summary.false_positive_conflict_rate_pct is None  # 0 conflicts -> NOT EVALUATED
    assert eval_summary.extraction_accuracy_pct is None  # custom company -> NOT EVALUATED (never fabricated)
    assert eval_summary.agent_success_rate_pct == 100.0

    # Report generation succeeded
    rep_files = ReportService(settings, db, repo).generate_esg_report(
        company="ValCorp",
        reporting_period="FY 2024",
        questionnaire_id=imp.questionnaire_id,
        workflow_run_id=out.workflow_run_id,
    )
    assert rep_files.markdown_path.exists()
    assert rep_files.html_path.exists()
    assert rep_files.xlsx_path and rep_files.xlsx_path.exists()

    # Check false-positive conflict guard directly on unitless page-number vs % pairs
    fake_page_a = {
        "evidence_id": "e1", "document_id": "d1", "value_numeric": "60", "unit": None,
        "extraction_method": "pypdf_digital", "source_text": "60 Board", "content_hash": "h1",
    }
    fake_page_b = {
        "evidence_id": "e2", "document_id": "d1", "value_numeric": "22.22", "unit": "%",
        "extraction_method": "pypdf_digital", "source_text": "22.22% women", "content_hash": "h2",
    }
    assert classify_evidence_pair(fake_page_a, fake_page_b) is None

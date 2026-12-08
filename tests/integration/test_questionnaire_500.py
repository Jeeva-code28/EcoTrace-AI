"""Stage 3 integration tests using the real 500-question Impactree CSV."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from core.config import Settings
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import DocumentRecord, EvidenceRecord
from services import ABSTENTION_TEXT, QuestionnaireService

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CSV_500_PATH = PROJECT_ROOT / "reference" / "Impactree_ESG_Questionnaire_500_Rows_draft.csv"


def test_500_question_csv_import_batch_rag_and_export(tmp_path: Path) -> None:
    assert CSV_500_PATH.exists()

    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        DATABASE_PATH=str(tmp_path / "qnr_500.db"),
        FASTEMBED_CACHE_PATH=str(tmp_path / "model_cache"),
    )
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    # Seed one real company document with Scope 1 & Electricity evidence (no water/governance evidence)
    doc = DocumentRecord(
        document_id=new_id("doc"),
        filename="demo_report.pdf",
        original_filename="demo_report.pdf",
        file_extension=".pdf",
        file_path=str(tmp_path / "demo_report.pdf"),
        file_size_bytes=1024,
        file_hash=compute_sha256_bytes(b"demo_report"),
        company="DemoCorp",
        reporting_year="2024",
        reporting_period="FY 2024",
    )
    repo.insert_document(doc)
    ev_scope1 = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        company="DemoCorp",
        metric_name="Scope 1 GHG emissions",
        metric_category="Environmental",
        value_raw="1,250",
        value_numeric="1250",
        unit="tCO2e",
        reporting_year="2024",
        reporting_period="FY 2024",
        source_document="demo_report.pdf",
        page_number=7,
        source_text="DemoCorp reported Scope 1 greenhouse gas emissions of 1,250 tCO2e in FY 2024.",
        content_hash=compute_sha256_bytes(b"scope1_ev"),
        extraction_method="pypdf_digital",
        extraction_confidence=0.92,
        document_hash=doc.file_hash,
    )
    repo.insert_evidence_batch([ev_scope1])

    q_service = QuestionnaireService(settings, db, repo, enable_semantic=False)
    imp = q_service.import_bytes(CSV_500_PATH.name, CSV_500_PATH.read_bytes())

    assert imp.imported_count == 500
    assert imp.error_count == 0
    assert imp.categories == {"Environmental": 200, "Social": 150, "Governance": 150}

    questions = repo.list_questions(imp.questionnaire_id)
    assert len(questions) == 500
    assert len({q["question_id"] for q in questions}) == 500

    # Batch execution across all 500 rows (10 batches of 50)
    progress_calls: list[tuple[int, int]] = []
    batch_res = q_service.process_questionnaire(
        imp.questionnaire_id,
        batch_size=50,
        progress_callback=lambda done, tot: progress_calls.append((done, tot)),
    )
    assert batch_res.processed_count == 500
    assert batch_res.batch_count == 10
    assert progress_calls[-1] == (500, 500)
    assert batch_res.verified_or_review_count >= 1
    assert batch_res.insufficient_count >= 1

    answered_rows = q_service.get_questionnaire_answers(imp.questionnaire_id)
    assert len(answered_rows) == 500
    scope1_row = next(r for r in answered_rows if r["question_id"] == "ESG-E001-01")
    assert "1,250 tCO2e" in scope1_row["answer_text"]
    assert scope1_row["source_document"] == "demo_report.pdf"
    assert "Page 7" in scope1_row["source_reference"]

    # Check unsupported governance question abstains cleanly
    gov_row = next(r for r in answered_rows if r["category"] == "Governance")
    assert gov_row["answer_status"] == "INSUFFICIENT_EVIDENCE"
    assert gov_row["answer_text"] == ABSTENTION_TEXT

    # Export CSV safely
    csv_text = q_service.export_answers_csv(imp.questionnaire_id)
    exported = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(exported) == 500
    assert exported[0]["question_id"] == "ESG-E001-01"


def test_malformed_csv_reports_row_errors_without_silent_drops(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        DATABASE_PATH=str(tmp_path / "malformed.db"),
    )
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)
    q_service = QuestionnaireService(settings, db, repo, enable_semantic=False)

    bad_csv = (
        "question_id,category,question_text,expected_unit\n"
        "Q1,Environmental,Total Scope 1 emissions?,tCO2e\n"
        "Q1,Environmental,Duplicate ID question?,tCO2e\n"
        "Q2,Social,,hours\n"
        "Q3,Governance,=HYPERLINK(\"http://evil.example\",\"Board?\"),yes/no\n"
    ).encode("utf-8")

    imp = q_service.import_bytes("bad.csv", bad_csv)
    assert imp.imported_count == 2
    assert imp.error_count == 2
    assert imp.row_errors[0].row_number == 3
    assert "Duplicate" in imp.row_errors[0].message
    assert imp.row_errors[1].row_number == 4
    assert "Missing question_text" in imp.row_errors[1].message

    # Verify formula-injection neutralization on export
    csv_out = q_service.export_answers_csv(imp.questionnaire_id)
    assert "'=HYPERLINK" in csv_out

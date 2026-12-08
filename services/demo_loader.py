"""Public demonstration dataset loader for local testing and Streamlit Community Cloud."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT, Settings
from core.exceptions import DuplicateDocumentError
from database import DatabaseManager, EcoTraceRepository
from services.document_service import DocumentService
from services.questionnaire_service import QuestionnaireService

DEMO_DIR: Path = PROJECT_ROOT / "data" / "demo"
DEMO_QNR_CSV: Path = PROJECT_ROOT / "reference" / "Impactree_ESG_Questionnaire_500_Rows_draft.csv"


def load_public_demo_dataset(
    settings: Settings,
    db: DatabaseManager,
    repo: EcoTraceRepository,
) -> dict[str, Any]:
    """Ingest curated public demo documents (PDF, XLSX, DOCX) and the 500-question CSV."""
    doc_svc = DocumentService(settings, repo)
    ingested_docs = 0
    skipped_dups = 0
    evidence_added = 0

    if DEMO_DIR.exists():
        for file_path in sorted(DEMO_DIR.iterdir()):
            if file_path.suffix.lower() not in {".pdf", ".xlsx", ".docx"}:
                continue
            try:
                summary = doc_svc.ingest_local_file(
                    file_path,
                    company="Infosys (Public Demo)",
                    reporting_year="2023",
                    reporting_period="FY 2022-23",
                    source_type="primary",
                    source_url="https://www.infosys.com/sustainability/",
                )
                ingested_docs += 1
                evidence_added += summary.evidence_count
            except DuplicateDocumentError:
                skipped_dups += 1

    qnr_id: str | None = None
    qnr_count = 0
    with db.transaction() as conn:
        existing_qnr = conn.execute("SELECT questionnaire_id, total_questions FROM questionnaires LIMIT 1;").fetchone()
    if existing_qnr:
        qnr_id = existing_qnr["questionnaire_id"]
        qnr_count = int(existing_qnr["total_questions"])
    elif DEMO_QNR_CSV.exists():
        q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
        imp = q_svc.import_bytes(DEMO_QNR_CSV.name, DEMO_QNR_CSV.read_bytes(), name="Impactree 500-Question ESG Benchmark")
        qnr_id = imp.questionnaire_id
        qnr_count = imp.imported_count

    return {
        "ingested_docs": ingested_docs,
        "skipped_duplicates": skipped_dups,
        "evidence_added": evidence_added,
        "questionnaire_id": qnr_id,
        "questionnaire_questions": qnr_count,
    }

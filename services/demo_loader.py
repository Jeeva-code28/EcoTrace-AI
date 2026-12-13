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
    demo_company = "Infosys (Public Demo)"
    demo_period = "FY 2022-23"
    demo_qnr_name = "Impactree 500-Question ESG Benchmark"

    demo_qnrs = [
        q for q in repo.list_questionnaires()
        if (q.get("company") or "").lower() == demo_company.lower() or q.get("name") == demo_qnr_name
    ]
    if demo_qnrs:
        qnr_id = demo_qnrs[0]["questionnaire_id"]
        qnr_count = int(demo_qnrs[0]["total_questions"])
        if not demo_qnrs[0].get("company"):
            repo.assign_questionnaire_workspace(qnr_id, demo_company, demo_period)
    elif DEMO_QNR_CSV.exists():
        q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
        imp = q_svc.import_bytes(
            DEMO_QNR_CSV.name,
            DEMO_QNR_CSV.read_bytes(),
            name=demo_qnr_name,
            company=demo_company,
            reporting_period=demo_period,
        )
        qnr_id = imp.questionnaire_id
        qnr_count = imp.imported_count

    return {
        "ingested_docs": ingested_docs,
        "skipped_duplicates": skipped_dups,
        "evidence_added": evidence_added,
        "questionnaire_id": qnr_id,
        "questionnaire_questions": qnr_count,
    }

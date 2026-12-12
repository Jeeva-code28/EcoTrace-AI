"""Integration tests for workspace isolation, report path hygiene, and safe resets."""

from __future__ import annotations

from pathlib import Path

from calculations import FactorRepository
from compliance import ComplianceEngine
from core.config import PROJECT_ROOT, Settings
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import (
    CalculationRecord,
    ComplianceResultRecord,
    DocumentRecord,
    EvidenceRecord,
)
from retrieval import RetrievalFilters
from services.questionnaire_service import QuestionnaireService
from services.report_service import ReportService
from verification.conflict_detection import ConflictDetector


def _seed_company_doc_and_evidence(
    repo: EcoTraceRepository,
    *,
    company: str,
    period: str,
    doc_name: str,
    file_hash: str,
    scope1_value: str,
    source_text: str,
) -> tuple[str, str]:
    doc_id = new_id("doc")
    repo.insert_document(
        DocumentRecord(
            document_id=doc_id,
            filename=f"{doc_id}_{doc_name}",
            original_filename=doc_name,
            file_extension=".pdf",
            file_path=f"/tmp/{doc_id}_{doc_name}",
            file_size_bytes=2048,
            file_hash=file_hash,
            company=company,
            reporting_year="2024",
            reporting_period=period,
            extraction_status="EXTRACTED",
            page_count=1,
        )
    )
    ev_id = new_id("ev")
    repo.insert_evidence_batch(
        [
            EvidenceRecord(
                evidence_id=ev_id,
                document_id=doc_id,
                company=company,
                metric_name="Scope 1 GHG emissions",
                metric_category="Environmental",
                value_raw=scope1_value,
                value_numeric=scope1_value.replace(",", ""),
                unit="tCO2e",
                reporting_year="2024",
                reporting_period=period,
                source_type="primary",
                source_document=doc_name,
                page_number=1,
                source_text=source_text,
                content_hash=new_id("h"),
                extraction_method="pypdf_text",
                extraction_confidence=0.9,
                document_hash=file_hash,
            )
        ]
    )
    return doc_id, ev_id


def test_cross_company_isolation_conflicts_rag_reports_and_resets(tmp_path: Path) -> None:
    db_path = tmp_path / "isolation.db"
    reports_dir = tmp_path / "custom_reports"
    uploads_dir = tmp_path / "custom_uploads"
    settings = Settings(
        _env_file=None,
        DATABASE_PATH=str(db_path),
        REPORTS_DIR=str(reports_dir),
        UPLOADS_DIR=str(uploads_dir),
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(db_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    # Seed reference tables via services
    FactorRepository(db, repo).seed_default_factors()
    ComplianceEngine(db, repo).loader.seed_framework_rules("BRSR")

    # Insert Company Alpha and Company Beta disclosures with different Scope 1 numbers
    _seed_company_doc_and_evidence(
        repo,
        company="Company Alpha",
        period="FY 2024",
        doc_name="alpha_report.pdf",
        file_hash="hash_alpha_001",
        scope1_value="1,200",
        source_text="Company Alpha total Scope 1 GHG emissions for FY 2024 stood at 1,200 tCO2e.",
    )
    _seed_company_doc_and_evidence(
        repo,
        company="Company Beta",
        period="FY 2024",
        doc_name="beta_report.pdf",
        file_hash="hash_beta_001",
        scope1_value="9,450",
        source_text="Company Beta reported Scope 1 GHG emissions of 9,450 tCO2e in FY 2024.",
    )

    # 1. Cross-company metrics must NOT trigger false conflicts
    detector = ConflictDetector(db, repo)
    cross_conflicts = detector.detect_conflicts()
    assert len(cross_conflicts) == 0

    # Same-company discrepancy SHOULD still trigger a conflict
    _seed_company_doc_and_evidence(
        repo,
        company="Company Alpha",
        period="FY 2024",
        doc_name="alpha_audit_addendum.pdf",
        file_hash="hash_alpha_002",
        scope1_value="1,550",
        source_text="Company Alpha revised Scope 1 GHG emissions for FY 2024 reached 1,550 tCO2e.",
    )
    alpha_conflicts = detector.detect_conflicts(company="Company Alpha")
    assert len(alpha_conflicts) == 1
    assert alpha_conflicts[0].conflict_type == "VALUE_CONFLICT"

    # 2. Scoped Hybrid RAG for Company Beta must NEVER return Alpha values
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    qnr_id, _ = q_svc.add_manual_question(
        question_text="What are the total Scope 1 GHG emissions?",
        category="Environmental",
        question_id="Q-ISO-1",
    )
    q_svc.process_questionnaire(
        qnr_id,
        filters=RetrievalFilters(company="Company Beta", reporting_period="FY 2024"),
        use_llm=False,
    )
    ans_rows = q_svc.get_questionnaire_answers(qnr_id)
    assert len(ans_rows) == 1
    ans_text = ans_rows[0]["answer_text"]
    assert "9,450" in ans_text
    assert "1,200" not in ans_text
    assert "1,550" not in ans_text

    # 3. Scoped calculation & compliance records + scoped ESG report folder
    repo.insert_calculation(
        CalculationRecord(
            calculation_id=new_id("calc"),
            company="Company Alpha",
            scope="Scope 1",
            methodology="activity-based",
            reporting_year="2024",
            activity_name="Diesel Combustion",
            activity_value="100",
            original_unit="litres",
            converted_value="100",
            converted_unit="litres",
            emission_factor_value="2.68",
            factor_source="EPA",
            factor_version="2024",
            formula="100 * 2.68",
            output_tco2e="0.2680",
            status="CALCULATED",
        )
    )
    repo.insert_calculation(
        CalculationRecord(
            calculation_id=new_id("calc"),
            company="Company Beta",
            scope="Scope 2",
            methodology="location-based",
            reporting_year="2024",
            activity_name="Purchased Electricity",
            activity_value="500",
            original_unit="MWh",
            converted_value="500",
            converted_unit="MWh",
            emission_factor_value="0.716",
            factor_source="CEA",
            factor_version="2024",
            formula="500 * 0.716",
            output_tco2e="358.0000",
            status="CALCULATED",
        )
    )
    with db.transaction() as conn:
        rule_id = conn.execute("SELECT rule_id FROM compliance_rules LIMIT 1;").fetchone()["rule_id"]
    repo.insert_compliance_result(
        ComplianceResultRecord(
            result_id=new_id("comp"),
            rule_id=rule_id,
            company="Company Alpha",
            reporting_year="2024",
            classification="DISCLOSED",
            rationale="Alpha rationale only",
        )
    )

    rep_svc = ReportService(settings, db, repo)
    rep = rep_svc.generate_esg_report(
        company="Company Beta",
        reporting_period="FY 2024",
        questionnaire_id=qnr_id,
    )
    assert rep.markdown_path.parent == (reports_dir / "company_beta" / "fy_2024").resolve()
    md_text = rep.markdown_path.read_text(encoding="utf-8")
    assert "Purchased Electricity" in md_text
    assert "Diesel Combustion" not in md_text
    assert "Alpha rationale only" not in md_text
    assert "VALUE_CONFLICT" not in md_text

    # 4. Selective clear removes Alpha only; Reset clears operational data while keeping seed rules
    cleared_alpha = repo.delete_company_workspace("Company Alpha")
    assert cleared_alpha["deleted_documents"] == 2
    assert len(repo.list_documents(company="Company Alpha")) == 0
    assert len(repo.list_documents(company="Company Beta")) == 1

    repo.reset_operational_workspace()
    counts_after = repo.get_dashboard_counts()
    assert counts_after["documents"] == 0
    assert counts_after["evidence"] == 0
    assert counts_after["calculations"] == 0
    with db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM emission_factors;").fetchone()[0] > 0
        assert conn.execute("SELECT COUNT(*) FROM compliance_rules;").fetchone()[0] > 0

    # Ensure repo root reports/ received zero files during this isolated test
    repo_reports = [p for p in (PROJECT_ROOT / "reports").iterdir() if p.name != ".gitkeep"]
    assert repo_reports == []

"""Integration tests for workspace isolation, report path hygiene, and safe resets."""

from __future__ import annotations

from pathlib import Path

from calculations import FactorRepository
from compliance import ApplicabilityContext, ComplianceEngine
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
    repo_reports_before = sorted(p for p in (PROJECT_ROOT / "reports").rglob("*") if p.is_file())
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
    repo_reports_after = sorted(p for p in (PROJECT_ROOT / "reports").rglob("*") if p.is_file())
    assert repo_reports_after == repo_reports_before


def test_ia_enhancements_reprocess_retry_and_extended_governance(tmp_path: Path) -> None:
    """Verify document facility propagation, reprocessing, retry_incomplete locking, and conflict actions."""
    from docx import Document as DocxDoc
    from services.document_service import DocumentService
    from verification.evidence_verification import VerificationService

    db_path = tmp_path / "ia_enh.db"
    settings = Settings(
        _env_file=None,
        DATABASE_PATH=str(db_path),
        REPORTS_DIR=str(tmp_path / "reports"),
        UPLOADS_DIR=str(tmp_path / "uploads"),
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(db_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    docx_path = tmp_path / "facility_scope1.docx"
    d = DocxDoc()
    d.add_paragraph("Bengaluru Campus reported Scope 1 GHG emissions of 1,450 tCO2e in FY 2024.")
    d.save(docx_path)

    doc_svc = DocumentService(settings, repo)
    ing = doc_svc.ingest_local_file(
        docx_path,
        company="EcoCorp",
        reporting_year="2024",
        reporting_period="FY 2024",
        facility="Bengaluru Campus",
        organisational_boundary="Operational Control",
        document_type="Sustainability Report",
    )
    assert ing.evidence_count >= 1
    ev_list = repo.list_evidence(document_id=ing.document.document_id)
    assert ev_list[0]["facility"] == "Bengaluru Campus"

    # Reprocess existing document without creating duplicate document error
    re_ing = doc_svc.reprocess_document(ing.document.document_id)
    assert re_ing.evidence_count >= 1
    assert len(repo.list_documents(company="EcoCorp")) == 1

    # Conflict action COMPARABILITY_MISMATCH maps safely into SQLite approvals CHECK constraint
    _seed_company_doc_and_evidence(
        repo,
        company="EcoCorp",
        period="FY 2024",
        doc_name="ecocorp_alt.pdf",
        file_hash="hash_ecocorp_alt",
        scope1_value="1,600",
        source_text="EcoCorp global boundary reported Scope 1 GHG emissions of 1,600 tCO2e in FY 2024.",
    )
    ver_svc = VerificationService(db, repo)
    conflicts = ver_svc.conflict_detector.detect_conflicts(company="EcoCorp")
    assert len(conflicts) >= 1
    res_conf = ver_svc.resolve_conflict(
        conflict_id=conflicts[0].conflict_id,
        resolved_value="1,450 (Facility) vs 1,600 (Global)",
        reviewer_name="ESG Lead",
        rationale="Different boundaries flagged as comparability mismatch.",
        decision="COMPARABILITY_MISMATCH",
    )
    assert res_conf["status"] == "COMPARABILITY_MISMATCH"

    # Questionnaire retry_incomplete preserves human-approved locked answers
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    qnr_id, _ = q_svc.add_manual_question(
        question_text="What are Scope 1 GHG emissions?",
        category="Environmental",
        question_id="Q-IA-1",
    )
    q_svc.add_manual_question(
        question_text="What is the company gender pay ratio?",
        category="Social",
        question_id="Q-IA-2",
        questionnaire_id=qnr_id,
    )
    first_run = q_svc.process_questionnaire(qnr_id, filters=RetrievalFilters(company="EcoCorp"), use_llm=False)
    assert first_run.processed_count == 2
    rows_before = {r["question_id"]: r for r in q_svc.get_questionnaire_answers(qnr_id)}
    assert rows_before["Q-IA-1"]["answer_status"] == "NEEDS_REVIEW"
    assert rows_before["Q-IA-2"]["answer_status"] == "INSUFFICIENT_EVIDENCE"

    ver_svc.approve_answer(
        answer_id=rows_before["Q-IA-1"]["answer_id"],
        reviewer_name="Auditor",
        rationale="Verified Scope 1 evidence.",
        decision="APPROVED",
    )
    retry_run = q_svc.process_questionnaire(
        qnr_id,
        filters=RetrievalFilters(company="EcoCorp"),
        use_llm=False,
        only_incomplete=True,
    )
    # Only Q-IA-2 should be retried; Q-IA-1 stays locked VERIFIED
    assert retry_run.processed_count == 1
    rows_after = {r["question_id"]: r for r in q_svc.get_questionnaire_answers(qnr_id)}
    assert rows_after["Q-IA-1"]["answer_status"] == "VERIFIED"
    assert rows_after["Q-IA-1"]["is_locked"] == 1

    rep = ReportService(settings, db, repo).generate_esg_report(
        company="EcoCorp",
        reporting_period="FY 2024",
        questionnaire_id=qnr_id,
        framework="BRSR + GHG Protocol Inventory",
        approval_scope="VERIFIED_ONLY",
    )
    md_out = rep.markdown_path.read_text(encoding="utf-8")
    assert "BRSR + GHG Protocol Inventory" in md_out
    assert "VERIFIED_ONLY" in md_out


def test_strict_entity_scoping_across_compliance_calcs_approvals_and_questionnaires(tmp_path: Path) -> None:
    """Verify company-less uploads never leak, approvals/audits isolate, and demo loader coexists with custom qnrs."""
    from agents.calculation import CalculationAgent, CalculationInput
    from agents.base import AgentContext
    from services.benchmark_service import BenchmarkService
    from services.demo_loader import load_public_demo_dataset
    from verification.evidence_verification import VerificationService

    db_path = tmp_path / "strict_scope.db"
    settings = Settings(
        _env_file=None,
        DATABASE_PATH=str(db_path),
        REPORTS_DIR=str(tmp_path / "reports"),
        UPLOADS_DIR=str(tmp_path / "uploads"),
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(db_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    # Seed an older unscoped document (company=None) with Scope 1 GHG + Electricity evidence
    unscoped_doc = new_id("doc")
    repo.insert_document(
        DocumentRecord(
            document_id=unscoped_doc,
            filename=f"{unscoped_doc}_legacy.pdf",
            original_filename="legacy_unscoped.pdf",
            file_extension=".pdf",
            file_path="/tmp/legacy.pdf",
            file_size_bytes=1024,
            file_hash="hash_legacy_unscoped_001",
            company=None,
            reporting_year="2022",
            reporting_period="FY 2022",
            extraction_status="EXTRACTED",
        )
    )
    repo.insert_evidence_batch(
        [
            EvidenceRecord(
                evidence_id=new_id("ev"),
                document_id=unscoped_doc,
                company=None,
                metric_name="Scope 1 GHG emissions",
                metric_category="Environmental",
                value_raw="999",
                value_numeric="999",
                unit="tCO2e",
                reporting_year="2022",
                reporting_period="FY 2022",
                source_type="primary",
                source_document="legacy_unscoped.pdf",
                page_number=1,
                source_text="Legacy unscoped Scope 1 GHG emissions 999 tCO2e and electricity 500 MWh.",
                content_hash="h_legacy_1",
                extraction_method="pypdf_digital",
                extraction_confidence=0.9,
                document_hash="hash_legacy_unscoped_001",
            ),
            EvidenceRecord(
                evidence_id=new_id("ev"),
                document_id=unscoped_doc,
                company=None,
                metric_name="Electricity consumption",
                metric_category="Environmental",
                value_raw="500",
                value_numeric="500",
                unit="MWh",
                reporting_year="2022",
                reporting_period="FY 2022",
                source_type="primary",
                source_document="legacy_unscoped.pdf",
                page_number=2,
                source_text="Legacy unscoped purchased electricity consumption 500 MWh.",
                content_hash="h_legacy_2",
                extraction_method="pypdf_digital",
                extraction_confidence=0.9,
                document_hash="hash_legacy_unscoped_001",
            ),
        ]
    )

    # Seed CleanCo with NO Scope 1 evidence at all (only governance)
    cleanco_doc = new_id("doc")
    repo.insert_document(
        DocumentRecord(
            document_id=cleanco_doc,
            filename=f"{cleanco_doc}_cleanco.pdf",
            original_filename="cleanco_2025.pdf",
            file_extension=".pdf",
            file_path="/tmp/cleanco.pdf",
            file_size_bytes=1024,
            file_hash="hash_cleanco_2025",
            company="CleanCo",
            reporting_year="2025",
            reporting_period="FY 2025",
            extraction_status="EXTRACTED",
        )
    )
    repo.insert_evidence_batch(
        [
            EvidenceRecord(
                evidence_id=new_id("ev"),
                document_id=cleanco_doc,
                company="CleanCo",
                metric_name="Board governance & oversight",
                metric_category="Governance",
                source_type="primary",
                source_document="cleanco_2025.pdf",
                page_number=1,
                source_text="CleanCo ESG Committee oversees governance.",
                content_hash="h_cleanco_gov",
                extraction_method="pypdf_digital",
                extraction_confidence=0.9,
                document_hash="hash_cleanco_2025",
                reporting_year="2025",
                reporting_period="FY 2025",
            )
        ]
    )

    # 1. ComplianceEngine & CalculationAgent for CleanCo MUST ignore legacy unscoped (company=None) evidence
    comp_res = ComplianceEngine(db, repo).evaluate_framework(
        "BRSR",
        context=ApplicabilityContext(company="CleanCo", reporting_year="FY 2025"),
    )
    by_rule = {r.rule_id: r for r in comp_res}
    assert by_rule["rule_brsr_p6_e7"].classification == "MISSING_DISCLOSURE"

    calc_agent = CalculationAgent()
    calc_out, _, _ = calc_agent.run(
        CalculationInput(),
        AgentContext(workflow_run_id="wf_cleanco_test", settings=settings, db=db, repo=repo, company="CleanCo", reporting_period="FY 2025"),
    )
    assert calc_out.calculations_executed == 0

    # 2. Custom questionnaire for CleanCo does NOT block demo_loader & stays separate in BenchmarkService & Approvals
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    q_clean, _ = q_svc.add_manual_question(
        question_text="Disclose CleanCo Scope 1 GHG emissions.",
        category="Environmental",
        question_id="CLEAN-1",
        company="CleanCo",
        reporting_period="FY 2025",
    )
    q_alpha, _ = q_svc.add_manual_question(
        question_text="Disclose Alpha Scope 1 GHG emissions.",
        category="Environmental",
        question_id="ALPHA-1",
        company="AlphaCo",
        reporting_period="FY 2025",
    )
    _seed_company_doc_and_evidence(
        repo,
        company="AlphaCo",
        period="FY 2025",
        doc_name="alpha_2025.pdf",
        file_hash="hash_alpha_2025_iso",
        scope1_value="777",
        source_text="AlphaCo reported Scope 1 GHG emissions of 777 tCO2e in FY 2025.",
    )
    q_svc.process_questionnaire(q_alpha, filters=RetrievalFilters(company="AlphaCo"), use_llm=False)
    alpha_ans = q_svc.get_questionnaire_answers(q_alpha)[0]
    VerificationService(db, repo).approve_answer(
        answer_id=alpha_ans["answer_id"],
        reviewer_name="Alpha Auditor",
        rationale="Verified AlphaCo disclosure.",
        decision="APPROVED",
    )

    # BenchmarkService scoped to CleanCo must NOT include AlphaCo's answered question
    cov_clean, _, ans_cnt_clean, tot_q_clean = BenchmarkService(settings, db, repo).compute_live_coverage_and_validation(company="CleanCo")
    assert tot_q_clean == 1
    assert ans_cnt_clean == 0
    assert cov_clean is None

    # Approvals & Report scoped to CleanCo must NOT include Alpha Auditor's approval
    assert repo.list_approvals(company="CleanCo") == []
    assert len(repo.list_approvals(company="AlphaCo")) == 1
    rep_clean = ReportService(settings, db, repo).generate_esg_report(
        company="CleanCo",
        reporting_period="FY 2025",
        questionnaire_id=q_clean,
    )
    assert "Alpha Auditor" not in rep_clean.markdown_path.read_text(encoding="utf-8")

    # demo_loader still imports the curated demo questionnaire cleanly despite CleanCo's existing questionnaire
    demo_res = load_public_demo_dataset(settings, db, repo)
    assert demo_res["questionnaire_questions"] == 500
    assert len(repo.list_questionnaires(company="Infosys (Public Demo)")) == 1
    assert len(repo.list_questionnaires(company="CleanCo")) == 1

    # RetrievalFilters(reporting_period='2024') matches evidence with reporting_year='2024' too
    q_yr_only, _ = q_svc.add_manual_question(
        question_text="What are AlphaCo Scope 1 GHG emissions?",
        category="Environmental",
        question_id="ALPHA-YR",
        company="AlphaCo",
    )
    yr_run = q_svc.process_questionnaire(
        q_yr_only,
        filters=RetrievalFilters(company="AlphaCo", reporting_period="2024"),
        use_llm=False,
    )
    assert yr_run.verified_or_review_count == 1

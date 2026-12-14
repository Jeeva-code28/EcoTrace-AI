"""Stage 5 tests for conflict classification, human approval, and audit preservation."""

from __future__ import annotations

from pathlib import Path
import pytest

from core.exceptions import SecurityError, ValidationError
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import AnswerRecord, DocumentRecord, EvidenceRecord, QuestionRecord, QuestionnaireRecord
from verification import VerificationService, classify_evidence_pair


def test_conflict_types_and_human_resolution(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "conf.db")
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    doc = DocumentRecord(
        document_id=new_id("doc"),
        filename="conf.pdf",
        original_filename="conf.pdf",
        file_extension=".pdf",
        file_path=str(tmp_path / "conf.pdf"),
        file_size_bytes=500,
        file_hash=compute_sha256_bytes(b"conf_doc"),
        company="AlphaCo",
        reporting_year="2024",
    )
    repo.insert_document(doc)

    base = dict(
        document_id=doc.document_id,
        company="AlphaCo",
        metric_name="Scope 1 GHG emissions",
        metric_category="Environmental",
        unit="tCO2e",
        reporting_year="2024",
        reporting_period="FY 2024",
        organisational_boundary="Global Consolidated",
        source_document="conf.pdf",
        extraction_method="pypdf_digital",
        document_hash=doc.file_hash,
    )

    ev_a = EvidenceRecord(
        evidence_id=new_id("ev"),
        value_raw="1000",
        value_numeric="1000",
        source_text="Actual audited Scope 1 GHG emissions: 1000 tCO2e.",
        content_hash=compute_sha256_bytes(b"a"),
        **base,
    )
    ev_b = EvidenceRecord(
        evidence_id=new_id("ev"),
        value_raw="1450",
        value_numeric="1450",
        source_text="Actual audited Scope 1 GHG emissions: 1450 tCO2e.",
        content_hash=compute_sha256_bytes(b"b"),
        **base,
    )
    ev_period = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        company="AlphaCo",
        metric_name="Electricity consumption",
        value_raw="500",
        value_numeric="500",
        unit="MWh",
        reporting_year="2023",
        reporting_period="FY 2023",
        source_document="conf.pdf",
        source_text="FY 2023 electricity consumption 500 MWh.",
        content_hash=compute_sha256_bytes(b"p1"),
        extraction_method="pypdf_digital",
        document_hash=doc.file_hash,
    )
    ev_period_2 = ev_period.model_copy(
        update={
            "evidence_id": new_id("ev"),
            "reporting_year": "2024",
            "reporting_period": "FY 2024",
            "content_hash": compute_sha256_bytes(b"p2"),
        }
    )

    repo.insert_evidence_batch([ev_a, ev_b, ev_period, ev_period_2])

    # Pairwise classification unit checks
    assert classify_evidence_pair(ev_a.model_dump(), ev_b.model_dump()) == "VALUE_CONFLICT"
    assert classify_evidence_pair(ev_period.model_dump(), ev_period_2.model_dump()) == "PERIOD_MISMATCH"
    ev_bound = ev_a.model_copy(update={"evidence_id": "ev_bnd", "organisational_boundary": "India Only", "content_hash": "bnd"})
    assert classify_evidence_pair(ev_a.model_dump(), ev_bound.model_dump()) == "BOUNDARY_MISMATCH"
    ev_est = ev_a.model_copy(update={"evidence_id": "ev_est", "source_text": "Estimated Scope 1 emissions 1000 tCO2e.", "content_hash": "est"})
    assert classify_evidence_pair(ev_a.model_dump(), ev_est.model_dump()) == "ACTUAL_ESTIMATED_MISMATCH"

    # Persist conflicts & verify human resolution preserves prior values
    ver_svc = VerificationService(db, repo)
    detected = ver_svc.conflict_detector.detect_conflicts()
    assert len(detected) >= 2
    val_conf = next(c for c in detected if c.conflict_type == "VALUE_CONFLICT")

    res = ver_svc.resolve_conflict(
        conflict_id=val_conf.conflict_id,
        resolved_value="1000 tCO2e",
        reviewer_name="Senior ESG Auditor",
        rationale="Verified against primary utility & diesel logbook.",
    )
    assert res["status"] == "RESOLVED"
    resolved_rows = ver_svc.list_conflicts(status="RESOLVED")
    assert len(resolved_rows) == 1
    assert {resolved_rows[0]["value_a"], resolved_rows[0]["value_b"]} == {"1000 tCO2e", "1450 tCO2e"}

    # Human answer approval locks answer against unapproved modification
    qnr = QuestionnaireRecord(questionnaire_id=new_id("qnr"), name="Approval QNR", total_questions=1)
    q = QuestionRecord(questionnaire_id=qnr.questionnaire_id, question_id="Q1", category="Environmental", question_text="Scope 1?")
    repo.create_questionnaire_with_questions(qnr, [q])
    q_pk = repo.list_questions(qnr.questionnaire_id)[0]["id"]
    ans = AnswerRecord(
        answer_id=new_id("ans"),
        question_pk=q_pk,
        answer_text="1000 tCO2e",
        evidence_ids=[ev_a.evidence_id],
        source_document="conf.pdf",
        source_reference="conf.pdf · Page 1",
        confidence=0.85,
        status="NEEDS_REVIEW",
    )
    repo.upsert_answer(ans)

    appr = ver_svc.approve_answer(answer_id=ans.answer_id, reviewer_name="Lead Auditor", rationale="Matches logbook.")
    assert appr["status"] == "VERIFIED"
    with pytest.raises(SecurityError):
        ver_svc.approve_answer(
            answer_id=ans.answer_id,
            reviewer_name="Unauthorized",
            rationale="Overwrite",
            decision="REJECTED",
        )


def test_citation_gated_approval_edit_bulk_and_xlsx_export(tmp_path: Path) -> None:
    import io
    import openpyxl
    from core.config import Settings
    from services.questionnaire_service import QuestionnaireService
    from services.report_service import ReportService

    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        DATABASE_PATH=str(tmp_path / "gated.db"),
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    doc = DocumentRecord(
        document_id=new_id("doc"),
        filename="g.pdf",
        original_filename="g.pdf",
        file_extension=".pdf",
        file_path=str(tmp_path / "g.pdf"),
        file_size_bytes=100,
        file_hash=compute_sha256_bytes(b"g_doc"),
    )
    repo.insert_document(doc)
    ev = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        source_document="g.pdf",
        page_number=2,
        source_text="Scope 1 GHG emissions were 500 tCO2e.",
        content_hash=compute_sha256_bytes(b"g_ev"),
        extraction_method="pypdf_digital",
        document_hash=doc.file_hash,
    )
    repo.insert_evidence_batch([ev])

    qnr = QuestionnaireRecord(questionnaire_id=new_id("qnr"), name="Gated QNR", total_questions=2)
    q1 = QuestionRecord(questionnaire_id=qnr.questionnaire_id, question_id="Q1", category="Environmental", question_text="Scope 1?")
    q2 = QuestionRecord(questionnaire_id=qnr.questionnaire_id, question_id="Q2", category="Social", question_text="Missing?")
    repo.create_questionnaire_with_questions(qnr, [q1, q2])
    qs = repo.list_questions(qnr.questionnaire_id)

    a_good = AnswerRecord(
        answer_id=new_id("ans"),
        question_pk=qs[0]["id"],
        answer_text="500 tCO2e",
        evidence_ids=[ev.evidence_id],
        source_document="g.pdf",
        source_reference="g.pdf · Page 2",
        confidence=0.82,
        status="NEEDS_REVIEW",
    )
    a_empty = AnswerRecord(
        answer_id=new_id("ans"),
        question_pk=qs[1]["id"],
        answer_text="No supporting evidence found in indexed documents.",
        evidence_ids=[],
        confidence=0.0,
        status="INSUFFICIENT_EVIDENCE",
    )
    repo.upsert_answer(a_good)
    repo.upsert_answer(a_empty)

    ver_svc = VerificationService(db, repo)
    # Cannot approve unsupported answer without evidence
    with pytest.raises(ValidationError):
        ver_svc.approve_answer(answer_id=a_empty.answer_id, reviewer_name="Reviewer", rationale="Try")

    # Edit unlocked answer cleanly
    edit_res = ver_svc.update_answer_text(
        answer_id=a_good.answer_id,
        new_answer_text="500 tCO2e (FY 2024 audited)",
        editor_name="Analyst",
        rationale="Added period clarity",
    )
    assert edit_res["status"] == "NEEDS_REVIEW"

    # Bulk approve promotes ONLY citation-verified a_good
    bulk = ver_svc.bulk_approve_eligible_answers(
        questionnaire_id=qnr.questionnaire_id,
        reviewer_name="Lead Auditor",
        rationale="Batch sign-off",
        min_confidence=0.60,
    )
    assert bulk == {"approved_count": 1, "skipped_count": 0}

    # Excel exports
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    q_xlsx = q_svc.export_answers_xlsx(qnr.questionnaire_id)
    wb_q = openpyxl.load_workbook(io.BytesIO(q_xlsx))
    assert "ESG_Questionnaire" in wb_q.sheetnames
    wb_q.close()

    rep_svc = ReportService(settings, db, repo)
    rep_xlsx = rep_svc.export_esg_excel_bytes(company="Demo", questionnaire_id=qnr.questionnaire_id)
    wb_r = openpyxl.load_workbook(io.BytesIO(rep_xlsx))
    assert {"Executive_Summary", "GHG_Calculations", "Compliance_Results", "Conflicts", "Questionnaire_Answers"}.issubset(
        set(wb_r.sheetnames)
    )
    wb_r.close()

    # VERIFIED_ONLY report scope filters CSV & XLSX questionnaire rows too
    rep_verified = rep_svc.generate_esg_report(
        company="Demo",
        questionnaire_id=qnr.questionnaire_id,
        approval_scope="VERIFIED_ONLY",
    )
    assert rep_verified.csv_path is not None
    csv_lines = rep_verified.csv_path.read_text(encoding="utf-8").splitlines()
    assert len(csv_lines) == 2  # header + 1 VERIFIED row (a_good)
    wb_ver = openpyxl.load_workbook(rep_verified.xlsx_path)
    assert wb_ver["Questionnaire_Answers"].max_row == 2
    wb_ver.close()

    # Adding manual question to existing questionnaire updates total_questions
    q_svc.add_manual_question(
        question_text="What is total water discharge?",
        category="Environmental",
        question_id="Q3",
        questionnaire_id=qnr.questionnaire_id,
    )
    qnr_meta = next(q for q in repo.list_questionnaires() if q["questionnaire_id"] == qnr.questionnaire_id)
    assert int(qnr_meta["total_questions"]) == 3

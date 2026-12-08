"""Stage 1 tests for SQLite schema initialization, foreign keys, and CRUD transactions."""

from __future__ import annotations

import pytest

from core.exceptions import DatabaseError, DuplicateDocumentError
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import (
    AgentRegistryRecord,
    AgentRunRecord,
    AnswerRecord,
    ApprovalRecord,
    AuditEventRecord,
    CalculationRecord,
    ComplianceResultRecord,
    ComplianceRuleRecord,
    ConflictRecord,
    DocumentRecord,
    EmissionFactorRecord,
    EvidenceRecord,
    QuestionRecord,
    QuestionnaireRecord,
    WorkflowRunRecord,
)

EXPECTED_TABLES = {
    "documents",
    "evidence",
    "evidence_fts",
    "questionnaires",
    "questions",
    "answers",
    "workflow_runs",
    "agent_registry",
    "agent_runs",
    "emission_factors",
    "calculations",
    "compliance_rules",
    "compliance_results",
    "conflicts",
    "approvals",
    "audit_events",
    "schema_migrations",
}


def test_clean_database_init_and_schema(tmp_path) -> None:
    db = DatabaseManager(tmp_path / "test_ecotrace.db")
    applied = db.apply_migrations()
    assert "001_initial_schema.sql" in applied
    # Idempotent re-run applies nothing new
    assert db.apply_migrations() == []

    tables = set(db.list_tables())
    assert EXPECTED_TABLES.issubset(tables)
    assert db.verify_foreign_keys() == []


def test_foreign_key_enforcement(tmp_path) -> None:
    db = DatabaseManager(tmp_path / "fk_test.db")
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    orphan_evidence = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id="non_existent_doc",
        source_document="missing.pdf",
        source_text="Sample text",
        content_hash="abc123",
        extraction_method="pypdf",
        document_hash="doc_hash_1",
    )
    with pytest.raises(DatabaseError):
        repo.insert_evidence_batch([orphan_evidence])


def test_database_read_write_and_dedup(tmp_path) -> None:
    db = DatabaseManager(tmp_path / "crud_test.db")
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    doc = DocumentRecord(
        document_id=new_id("doc"),
        filename="sample.pdf",
        original_filename="sample.pdf",
        file_extension=".pdf",
        file_path="data/uploads/sample.pdf",
        file_size_bytes=1234,
        file_hash="sha256_unique_doc_1",
        company="TestCorp",
        reporting_year="2024",
    )
    repo.insert_document(doc)
    assert repo.get_document(doc.document_id)["company"] == "TestCorp"

    # Duplicate hash blocked
    dup = doc.model_copy(update={"document_id": new_id("doc")})
    with pytest.raises(DuplicateDocumentError):
        repo.insert_document(dup)

    ev1 = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        company="TestCorp",
        metric_name="Scope 1 emissions",
        metric_category="Environmental",
        value_raw="1200",
        value_numeric="1200",
        unit="tCO2e",
        reporting_year="2024",
        source_document="sample.pdf",
        page_number=4,
        source_text="Total Scope 1 GHG emissions were 1200 tCO2e in 2024.",
        content_hash="ev_hash_1",
        extraction_method="pypdf",
        extraction_confidence=0.9,
        document_hash=doc.file_hash,
    )
    ev2 = ev1.model_copy(
        update={
            "evidence_id": new_id("ev"),
            "value_raw": "1350",
            "value_numeric": "1350",
            "page_number": 9,
            "content_hash": "ev_hash_2",
        }
    )
    assert repo.insert_evidence_batch([ev1, ev2]) == 2
    assert len(repo.list_evidence(doc.document_id)) == 2

    # Questionnaire + Question + Answer + Workflow + Agent + Calculation + Compliance + Conflict + Approval + Audit
    qnr = QuestionnaireRecord(questionnaire_id=new_id("qnr"), name="Test QNR", total_questions=1)
    q = QuestionRecord(
        questionnaire_id=qnr.questionnaire_id,
        question_id="Q-001",
        category="Environmental",
        question_text="What is Scope 1 emissions?",
    )
    repo.create_questionnaire_with_questions(qnr, [q])
    saved_questions = repo.list_questions(qnr.questionnaire_id)
    assert len(saved_questions) == 1
    q_pk = saved_questions[0]["id"]

    wf = WorkflowRunRecord(workflow_run_id=new_id("wf"), objective="Assess TestCorp ESG")
    repo.create_workflow_run(wf)

    ans = AnswerRecord(
        answer_id=new_id("ans"),
        question_pk=q_pk,
        workflow_run_id=wf.workflow_run_id,
        answer_text="1200 tCO2e",
        evidence_ids=[ev1.evidence_id],
        source_document="sample.pdf",
        source_reference="Page 4",
        confidence=0.9,
        status="VERIFIED",
    )
    repo.upsert_answer(ans)

    agent = AgentRegistryRecord(
        agent_id="orchestrator",
        name="Orchestrator",
        description="Controls workflow",
        input_schema_name="OrchestratorInput",
        output_schema_name="OrchestratorOutput",
    )
    repo.upsert_agent_registry(agent)
    repo.insert_agent_run(
        AgentRunRecord(
            execution_id=new_id("run"),
            workflow_run_id=wf.workflow_run_id,
            agent_id="orchestrator",
            status="COMPLETED",
        )
    )

    factor = EmissionFactorRecord(
        factor_id=new_id("ef"),
        factor_code="IN_GRID_2023",
        scope="Scope 2",
        category="Purchased Electricity",
        activity_name="Grid Electricity",
        activity_unit="MWh",
        factor_value="0.716",
        factor_unit="tCO2e/MWh",
        region="India",
        source_name="CEA CO2 Baseline Database",
        source_url="https://cea.nic.in/",
        version="v19.0",
    )
    repo.insert_emission_factor(factor)
    repo.insert_calculation(
        CalculationRecord(
            calculation_id=new_id("calc"),
            workflow_run_id=wf.workflow_run_id,
            factor_id=factor.factor_id,
            scope="Scope 2",
            methodology="location-based",
            activity_name="Grid Electricity",
            activity_value="100",
            original_unit="MWh",
            converted_value="100",
            converted_unit="MWh",
            emission_factor_value="0.716",
            factor_source="CEA CO2 Baseline Database",
            factor_version="v19.0",
            formula="100 * 0.716",
            output_tco2e="71.600",
        )
    )

    rule = ComplianceRuleRecord(
        rule_id=new_id("rule"),
        framework="BRSR",
        rule_code="BRSR-P6-E1",
        title="Energy & GHG Disclosure",
        description="Disclose Scope 1 and Scope 2 emissions.",
        esg_category="Environmental",
        required_metrics=["Scope 1 emissions"],
        authority_source="SEBI BRSR Core",
        version="2023",
    )
    repo.insert_compliance_rule(rule)
    repo.insert_compliance_result(
        ComplianceResultRecord(
            result_id=new_id("cres"),
            workflow_run_id=wf.workflow_run_id,
            rule_id=rule.rule_id,
            classification="DISCLOSED",
            rationale="Scope 1 evidence found.",
            evidence_ids=[ev1.evidence_id],
        )
    )

    conflict = ConflictRecord(
        conflict_id=new_id("conf"),
        workflow_run_id=wf.workflow_run_id,
        question_pk=q_pk,
        metric_name="Scope 1 emissions",
        conflict_type="VALUE_CONFLICT",
        evidence_a_id=ev1.evidence_id,
        evidence_b_id=ev2.evidence_id,
        value_a="1200 tCO2e",
        value_b="1350 tCO2e",
    )
    repo.insert_conflict(conflict)
    repo.insert_approval(
        ApprovalRecord(
            approval_id=new_id("appr"),
            target_type="conflict",
            target_id=conflict.conflict_id,
            decision="ESCALATED",
            reviewer_name="ESG Analyst",
            rationale="Pending primary fuel invoice verification.",
        )
    )
    repo.log_audit_event(
        AuditEventRecord(
            event_id=new_id("evt"),
            workflow_run_id=wf.workflow_run_id,
            event_type="CONFLICT_FLAGGED",
            actor="verification_agent",
            entity_type="conflict",
            entity_id=conflict.conflict_id,
            summary="Flagged numeric discrepancy between pages 4 and 9.",
        )
    )

    counts = repo.get_dashboard_counts()
    assert counts["documents"] == 1
    assert counts["evidence"] == 2
    assert counts["questions"] == 1
    assert counts["answers"] == 1
    assert counts["open_conflicts"] == 1
    assert counts["calculations"] == 1
    assert db.verify_foreign_keys() == []

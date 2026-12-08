"""Parameterized SQLite repository operations for EcoTrace AI."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from core.exceptions import DuplicateDocumentError
from database.db import DatabaseManager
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


def new_id(prefix: str) -> str:
    """Generate a readable, collision-resistant prefixed UUID string."""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class EcoTraceRepository:
    """Transactional data-access layer for all 15 SQLite tables."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # --- Documents & Evidence ---

    def insert_document(self, doc: DocumentRecord) -> DocumentRecord:
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT document_id FROM documents WHERE file_hash = ?;", (doc.file_hash,)
            ).fetchone()
            if existing:
                raise DuplicateDocumentError(
                    f"Document with identical hash already exists ({existing['document_id']})."
                )
            conn.execute(
                """
                INSERT INTO documents (
                    document_id, filename, original_filename, file_extension, file_path,
                    file_size_bytes, file_hash, company, reporting_year, reporting_period,
                    source_type, source_url, extraction_status, page_count, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    doc.document_id,
                    doc.filename,
                    doc.original_filename,
                    doc.file_extension,
                    doc.file_path,
                    doc.file_size_bytes,
                    doc.file_hash,
                    doc.company,
                    doc.reporting_year,
                    doc.reporting_period,
                    doc.source_type,
                    doc.source_url,
                    doc.extraction_status,
                    doc.page_count,
                    json.dumps(doc.metadata),
                ),
            )
        return doc

    def get_document(self, document_id: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE document_id = ?;", (document_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_document_by_hash(self, file_hash: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE file_hash = ?;", (file_hash,)
            ).fetchone()
        return dict(row) if row else None

    def list_documents(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT * FROM documents ORDER BY created_at DESC;").fetchall()
        return [dict(r) for r in rows]

    def update_document_status(
        self, document_id: str, status: str, page_count: int | None = None
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE documents
                SET extraction_status = ?,
                    page_count = COALESCE(?, page_count),
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE document_id = ?;
                """,
                (status, page_count, document_id),
            )

    def insert_evidence_batch(self, items: list[EvidenceRecord]) -> int:
        if not items:
            return 0
        with self.db.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO evidence (
                    evidence_id, document_id, company, metric_name, metric_category,
                    value_raw, value_numeric, unit, reporting_year, reporting_period,
                    facility, organisational_boundary, source_type, source_url,
                    source_document, page_number, sheet_name, cell_reference,
                    source_text, content_hash, embedding_ref, extraction_method,
                    extraction_confidence, document_hash, is_duplicate
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        item.evidence_id,
                        item.document_id,
                        item.company,
                        item.metric_name,
                        item.metric_category,
                        item.value_raw,
                        item.value_numeric,
                        item.unit,
                        item.reporting_year,
                        item.reporting_period,
                        item.facility,
                        item.organisational_boundary,
                        item.source_type,
                        item.source_url,
                        item.source_document,
                        item.page_number,
                        item.sheet_name,
                        item.cell_reference,
                        item.source_text,
                        item.content_hash,
                        item.embedding_ref,
                        item.extraction_method,
                        item.extraction_confidence,
                        item.document_hash,
                        1 if item.is_duplicate else 0,
                    )
                    for item in items
                ],
            )
        return len(items)

    def get_evidence(self, evidence_id: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM evidence WHERE evidence_id = ?;", (evidence_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_evidence(self, document_id: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            if document_id:
                rows = conn.execute(
                    "SELECT * FROM evidence WHERE document_id = ? ORDER BY created_at DESC LIMIT ?;",
                    (document_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM evidence ORDER BY created_at DESC LIMIT ?;", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    # --- Questionnaires, Questions & Answers ---

    def create_questionnaire_with_questions(
        self, questionnaire: QuestionnaireRecord, questions: list[QuestionRecord]
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO questionnaires (
                    questionnaire_id, name, source_filename, file_hash, total_questions, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    questionnaire.questionnaire_id,
                    questionnaire.name,
                    questionnaire.source_filename,
                    questionnaire.file_hash,
                    len(questions),
                    json.dumps(questionnaire.metadata),
                ),
            )
            conn.executemany(
                """
                INSERT INTO questions (
                    questionnaire_id, question_id, category, subcategory, metric_id,
                    metric_name, question_type, question_text, expected_response_type,
                    expected_unit, suggested_evidence, reporting_period, facility_or_boundary,
                    applicability, priority, difficulty, mapped_metric, framework_indicator
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        questionnaire.questionnaire_id,
                        q.question_id,
                        q.category,
                        q.subcategory,
                        q.metric_id,
                        q.metric_name,
                        q.question_type,
                        q.question_text,
                        q.expected_response_type,
                        q.expected_unit,
                        q.suggested_evidence,
                        q.reporting_period,
                        q.facility_or_boundary,
                        q.applicability,
                        q.priority,
                        q.difficulty,
                        q.mapped_metric,
                        q.framework_indicator,
                    )
                    for q in questions
                ],
            )

    def list_questions(self, questionnaire_id: str) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM questions WHERE questionnaire_id = ? ORDER BY id ASC;",
                (questionnaire_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_answer(self, answer: AnswerRecord) -> AnswerRecord:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO answers (
                    answer_id, question_pk, workflow_run_id, answer_text, mapped_metric,
                    evidence_ids_json, source_document, source_reference, reporting_period,
                    retrieval_info_json, confidence, status, is_calculated, is_locked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    answer.answer_id,
                    answer.question_pk,
                    answer.workflow_run_id,
                    answer.answer_text,
                    answer.mapped_metric,
                    json.dumps(answer.evidence_ids),
                    answer.source_document,
                    answer.source_reference,
                    answer.reporting_period,
                    json.dumps(answer.retrieval_info),
                    answer.confidence,
                    answer.status,
                    1 if answer.is_calculated else 0,
                    1 if answer.is_locked else 0,
                ),
            )
        return answer

    # --- Workflows, Agents, Calculations, Compliance, Conflicts, Approvals & Audit ---

    def create_workflow_run(self, wf: WorkflowRunRecord) -> WorkflowRunRecord:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO workflow_runs (
                    workflow_run_id, objective, company, reporting_period, status,
                    last_completed_agent, checkpoint_json, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    wf.workflow_run_id,
                    wf.objective,
                    wf.company,
                    wf.reporting_period,
                    wf.status,
                    wf.last_completed_agent,
                    json.dumps(wf.checkpoint),
                    wf.error_message,
                ),
            )
        return wf

    def upsert_agent_registry(self, agent: AgentRegistryRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO agent_registry (
                    agent_id, name, description, input_schema_name, output_schema_name,
                    dependencies_json, is_active
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    input_schema_name = excluded.input_schema_name,
                    output_schema_name = excluded.output_schema_name,
                    dependencies_json = excluded.dependencies_json,
                    is_active = excluded.is_active,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now');
                """,
                (
                    agent.agent_id,
                    agent.name,
                    agent.description,
                    agent.input_schema_name,
                    agent.output_schema_name,
                    json.dumps(agent.dependencies),
                    1 if agent.is_active else 0,
                ),
            )

    def insert_agent_run(self, run: AgentRunRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO agent_runs (
                    execution_id, workflow_run_id, agent_id, status, input_summary,
                    output_reference, logs_json, error_message, retry_count,
                    token_usage, estimated_cost_usd, started_at, ended_at, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    run.execution_id,
                    run.workflow_run_id,
                    run.agent_id,
                    run.status,
                    run.input_summary,
                    run.output_reference,
                    json.dumps(run.logs),
                    run.error_message,
                    run.retry_count,
                    run.token_usage,
                    run.estimated_cost_usd,
                    run.started_at,
                    run.ended_at,
                    run.duration_ms,
                ),
            )

    def insert_emission_factor(self, factor: EmissionFactorRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO emission_factors (
                    factor_id, factor_code, scope, category, activity_name, activity_unit,
                    factor_value, factor_unit, region, source_name, source_url, version, valid_year
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    factor.factor_id,
                    factor.factor_code,
                    factor.scope,
                    factor.category,
                    factor.activity_name,
                    factor.activity_unit,
                    factor.factor_value,
                    factor.factor_unit,
                    factor.region,
                    factor.source_name,
                    factor.source_url,
                    factor.version,
                    factor.valid_year,
                ),
            )

    def insert_calculation(self, calc: CalculationRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO calculations (
                    calculation_id, workflow_run_id, factor_id, scope, methodology,
                    company, facility, organisational_boundary, reporting_year,
                    activity_name, activity_value, original_unit, converted_value,
                    converted_unit, emission_factor_value, factor_source, factor_version,
                    formula, output_tco2e, status, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    calc.calculation_id,
                    calc.workflow_run_id,
                    calc.factor_id,
                    calc.scope,
                    calc.methodology,
                    calc.company,
                    calc.facility,
                    calc.organisational_boundary,
                    calc.reporting_year,
                    calc.activity_name,
                    calc.activity_value,
                    calc.original_unit,
                    calc.converted_value,
                    calc.converted_unit,
                    calc.emission_factor_value,
                    calc.factor_source,
                    calc.factor_version,
                    calc.formula,
                    calc.output_tco2e,
                    calc.status,
                    json.dumps(calc.evidence_ids),
                ),
            )

    def insert_compliance_rule(self, rule: ComplianceRuleRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO compliance_rules (
                    rule_id, framework, rule_code, title, description, esg_category,
                    required_metrics_json, applicability_condition, materiality_required,
                    is_provisional, authority_source, version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    rule.rule_id,
                    rule.framework,
                    rule.rule_code,
                    rule.title,
                    rule.description,
                    rule.esg_category,
                    json.dumps(rule.required_metrics),
                    rule.applicability_condition,
                    1 if rule.materiality_required else 0,
                    1 if rule.is_provisional else 0,
                    rule.authority_source,
                    rule.version,
                ),
            )

    def insert_compliance_result(self, result: ComplianceResultRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO compliance_results (
                    result_id, workflow_run_id, rule_id, company, reporting_year,
                    classification, rationale, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    result.result_id,
                    result.workflow_run_id,
                    result.rule_id,
                    result.company,
                    result.reporting_year,
                    result.classification,
                    result.rationale,
                    json.dumps(result.evidence_ids),
                ),
            )

    def insert_conflict(self, conflict: ConflictRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO conflicts (
                    conflict_id, workflow_run_id, question_pk, metric_name, conflict_type,
                    evidence_a_id, evidence_b_id, value_a, value_b, details_json,
                    status, resolved_value, resolution_notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    conflict.conflict_id,
                    conflict.workflow_run_id,
                    conflict.question_pk,
                    conflict.metric_name,
                    conflict.conflict_type,
                    conflict.evidence_a_id,
                    conflict.evidence_b_id,
                    conflict.value_a,
                    conflict.value_b,
                    json.dumps(conflict.details),
                    conflict.status,
                    conflict.resolved_value,
                    conflict.resolution_notes,
                ),
            )

    def insert_approval(self, approval: ApprovalRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    approval_id, target_type, target_id, decision, reviewer_name,
                    rationale, previous_state_json, new_state_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    approval.approval_id,
                    approval.target_type,
                    approval.target_id,
                    approval.decision,
                    approval.reviewer_name,
                    approval.rationale,
                    json.dumps(approval.previous_state),
                    json.dumps(approval.new_state),
                ),
            )

    def log_audit_event(self, event: AuditEventRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO audit_events (
                    event_id, workflow_run_id, event_type, actor, entity_type,
                    entity_id, summary, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    event.event_id,
                    event.workflow_run_id,
                    event.event_type,
                    event.actor,
                    event.entity_type,
                    event.entity_id,
                    event.summary,
                    json.dumps(event.payload),
                ),
            )

    def get_dashboard_counts(self) -> dict[str, int]:
        """Compute live overview counts strictly from SQLite tables."""
        queries = {
            "documents": "SELECT COUNT(*) FROM documents;",
            "evidence": "SELECT COUNT(*) FROM evidence;",
            "questionnaires": "SELECT COUNT(*) FROM questionnaires;",
            "questions": "SELECT COUNT(*) FROM questions;",
            "answers": "SELECT COUNT(*) FROM answers;",
            "workflow_runs": "SELECT COUNT(*) FROM workflow_runs;",
            "open_conflicts": "SELECT COUNT(*) FROM conflicts WHERE status = 'OPEN';",
            "calculations": "SELECT COUNT(*) FROM calculations;",
        }
        counts: dict[str, int] = {}
        with self.db.transaction() as conn:
            for key, sql in queries.items():
                counts[key] = int(conn.execute(sql).fetchone()[0])
        return counts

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

    def list_documents(
        self,
        *,
        company: str | None = None,
        reporting_period: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if company:
            clauses.append("LOWER(COALESCE(company, '')) = LOWER(?)")
            params.append(company)
        if reporting_period:
            clauses.append("(COALESCE(reporting_period, '') = ? OR COALESCE(reporting_year, '') = ?)")
            params.extend([reporting_period, reporting_period])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM documents {where} ORDER BY created_at DESC;",
                params,
            ).fetchall()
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

    def list_evidence(
        self,
        document_id: str | None = None,
        limit: int = 500,
        *,
        company: str | None = None,
        reporting_period: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if document_id:
            clauses.append("document_id = ?")
            params.append(document_id)
        if company:
            clauses.append("LOWER(COALESCE(company, '')) = LOWER(?)")
            params.append(company)
        if reporting_period:
            clauses.append("(COALESCE(reporting_period, '') = ? OR COALESCE(reporting_year, '') = ?)")
            params.extend([reporting_period, reporting_period])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM evidence {where} ORDER BY created_at DESC LIMIT ?;",
                params,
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

    def list_questionnaires(
        self,
        *,
        company: str | None = None,
        include_unassigned: bool = False,
    ) -> list[dict[str, Any]]:
        """List questionnaires ordered newest-first, optionally scoped to an entity workspace."""
        with self.db.transaction() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM questionnaires ORDER BY created_at DESC;").fetchall()]
        result: list[dict[str, Any]] = []
        target = company.strip().lower() if company else None
        for r in rows:
            meta = json.loads(r.get("metadata_json") or "{}")
            q_comp = (meta.get("company") or "").strip() or None
            q_per = (meta.get("reporting_period") or "").strip() or None
            r["company"] = q_comp
            r["reporting_period"] = q_per
            if target:
                if q_comp and q_comp.lower() == target:
                    result.append(r)
                elif include_unassigned and not q_comp:
                    result.append(r)
            else:
                result.append(r)
        return result

    def assign_questionnaire_workspace(
        self,
        questionnaire_id: str,
        company: str | None,
        reporting_period: str | None = None,
    ) -> None:
        """Tag an existing questionnaire's metadata with an entity workspace."""
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM questionnaires WHERE questionnaire_id = ?;",
                (questionnaire_id,),
            ).fetchone()
            if not row:
                return
            meta = json.loads(row["metadata_json"] or "{}")
            if company and company.strip():
                meta["company"] = company.strip()
            else:
                meta.pop("company", None)
            if reporting_period and reporting_period.strip():
                meta["reporting_period"] = reporting_period.strip()
            else:
                meta.pop("reporting_period", None)
            conn.execute(
                "UPDATE questionnaires SET metadata_json = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE questionnaire_id = ?;",
                (json.dumps(meta), questionnaire_id),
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

    def list_approvals(
        self,
        *,
        company: str | None = None,
        questionnaire_id: str | None = None,
        target_type: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """List human approvals, strictly scoped by entity/questionnaire when specified."""
        with self.db.transaction() as conn:
            where_t = "WHERE target_type = ?" if target_type else ""
            params_t = (target_type,) if target_type else ()
            rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM approvals {where_t} ORDER BY created_at DESC;",
                    params_t,
                ).fetchall()
            ]
            if not company and not questionnaire_id:
                return rows[:limit]

            allowed_targets: set[str] = set()
            if questionnaire_id:
                q_ans = conn.execute(
                    "SELECT a.answer_id FROM answers a JOIN questions q ON q.id = a.question_pk WHERE q.questionnaire_id = ?;",
                    (questionnaire_id,),
                ).fetchall()
                allowed_targets.update(r["answer_id"] for r in q_ans)

            if company:
                scoped_qids = [q["questionnaire_id"] for q in self.list_questionnaires(company=company)]
                if scoped_qids:
                    ph = ",".join("?" for _ in scoped_qids)
                    for r in conn.execute(
                        f"SELECT a.answer_id FROM answers a JOIN questions q ON q.id = a.question_pk WHERE q.questionnaire_id IN ({ph});",
                        scoped_qids,
                    ).fetchall():
                        allowed_targets.add(r["answer_id"])
                for r in conn.execute(
                    "SELECT c.conflict_id FROM conflicts c JOIN evidence e ON e.evidence_id = c.evidence_a_id WHERE LOWER(COALESCE(e.company, '')) = LOWER(?);",
                    (company,),
                ).fetchall():
                    allowed_targets.add(r["conflict_id"])
                for r in conn.execute(
                    "SELECT calculation_id FROM calculations WHERE LOWER(COALESCE(company, '')) = LOWER(?);",
                    (company,),
                ).fetchall():
                    allowed_targets.add(r["calculation_id"])
                for r in conn.execute(
                    "SELECT result_id FROM compliance_results WHERE LOWER(COALESCE(company, '')) = LOWER(?);",
                    (company,),
                ).fetchall():
                    allowed_targets.add(r["result_id"])

        return [r for r in rows if r["target_id"] in allowed_targets][:limit]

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

    def list_workspace_entities(self) -> list[dict[str, str]]:
        """List distinct entity/period workspaces currently stored in SQLite."""
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT
                    TRIM(company) AS company,
                    TRIM(COALESCE(NULLIF(reporting_period, ''), NULLIF(reporting_year, ''), '')) AS period
                FROM (
                    SELECT company, reporting_period, reporting_year FROM documents WHERE COALESCE(TRIM(company), '') != ''
                    UNION
                    SELECT company, NULL AS reporting_period, reporting_year FROM calculations WHERE COALESCE(TRIM(company), '') != ''
                    UNION
                    SELECT company, NULL AS reporting_period, reporting_year FROM compliance_results WHERE COALESCE(TRIM(company), '') != ''
                )
                ORDER BY LOWER(company) ASC, period DESC;
                """
            ).fetchall()
            qnr_rows = conn.execute("SELECT metadata_json FROM questionnaires;").fetchall()
        entities = [{"company": r["company"], "period": r["period"]} for r in rows]
        seen = {(e["company"].lower(), e["period"].lower()) for e in entities}
        for qr in qnr_rows:
            meta = json.loads(qr["metadata_json"] or "{}")
            qc = (meta.get("company") or "").strip()
            qp = (meta.get("reporting_period") or "").strip()
            if qc and (qc.lower(), qp.lower()) not in seen:
                seen.add((qc.lower(), qp.lower()))
                entities.append({"company": qc, "period": qp})
        entities.sort(key=lambda e: (e["company"].lower(), e["period"]))
        return entities

    def get_dashboard_counts(
        self,
        *,
        company: str | None = None,
        reporting_period: str | None = None,
    ) -> dict[str, int]:
        """Compute live overview counts strictly from SQLite tables (optionally workspace-scoped)."""
        with self.db.transaction() as conn:
            if not company and not reporting_period:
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
                return {key: int(conn.execute(sql).fetchone()[0]) for key, sql in queries.items()}

            doc_clauses: list[str] = []
            doc_params: list[Any] = []
            ev_conf_clauses: list[str] = []
            calc_clauses: list[str] = []
            calc_params: list[Any] = []
            if company:
                doc_clauses.append("LOWER(COALESCE(company, '')) = LOWER(?)")
                doc_params.append(company)
                ev_conf_clauses.append("LOWER(COALESCE(e.company, '')) = LOWER(?)")
                calc_clauses.append("LOWER(COALESCE(company, '')) = LOWER(?)")
                calc_params.append(company)
            if reporting_period:
                doc_clauses.append("(COALESCE(reporting_period, '') = ? OR COALESCE(reporting_year, '') = ?)")
                doc_params.extend([reporting_period, reporting_period])
                ev_conf_clauses.append("(COALESCE(e.reporting_period, '') = ? OR COALESCE(e.reporting_year, '') = ?)")
                calc_clauses.append("COALESCE(reporting_year, '') = ?")
                calc_params.append(reporting_period)

            doc_where = f"WHERE {' AND '.join(doc_clauses)}" if doc_clauses else ""
            calc_where = f"WHERE {' AND '.join(calc_clauses)}" if calc_clauses else ""
            ev_conf_clauses_str = f"AND {' AND '.join(ev_conf_clauses)}" if ev_conf_clauses else ""
            scoped_qnrs = self.list_questionnaires(company=company)
            qids = [q["questionnaire_id"] for q in scoped_qnrs]
            if company and not qids:
                qnr_cnt, q_cnt, ans_cnt = 0, 0, 0
            elif qids:
                placeholders = ",".join("?" for _ in qids)
                qnr_cnt = len(qids)
                q_cnt = int(conn.execute(f"SELECT COUNT(*) FROM questions WHERE questionnaire_id IN ({placeholders});", qids).fetchone()[0])
                ans_cnt = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM answers a JOIN questions q ON q.id = a.question_pk WHERE q.questionnaire_id IN ({placeholders});",
                        qids,
                    ).fetchone()[0]
                )
            else:
                qnr_cnt = int(conn.execute("SELECT COUNT(*) FROM questionnaires;").fetchone()[0])
                q_cnt = int(conn.execute("SELECT COUNT(*) FROM questions;").fetchone()[0])
                ans_cnt = int(conn.execute("SELECT COUNT(*) FROM answers;").fetchone()[0])

            return {
                "documents": int(conn.execute(f"SELECT COUNT(*) FROM documents {doc_where};", doc_params).fetchone()[0]),
                "evidence": int(conn.execute(f"SELECT COUNT(*) FROM evidence {doc_where};", doc_params).fetchone()[0]),
                "questionnaires": qnr_cnt,
                "questions": q_cnt,
                "answers": ans_cnt,
                "workflow_runs": int(
                    conn.execute(
                        "SELECT COUNT(*) FROM workflow_runs WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?));",
                        (company, company),
                    ).fetchone()[0]
                ),
                "open_conflicts": int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM conflicts c JOIN evidence e ON e.evidence_id = c.evidence_a_id WHERE c.status = 'OPEN' {ev_conf_clauses_str};",
                        doc_params,
                    ).fetchone()[0]
                ),
                "calculations": int(conn.execute(f"SELECT COUNT(*) FROM calculations {calc_where};", calc_params).fetchone()[0]),
            }

    def delete_company_workspace(self, company: str, reporting_period: str | None = None) -> dict[str, Any]:
        """Delete operational records strictly for the specified company/period workspace."""
        removed_paths: list[str] = []
        deleted_docs = 0
        deleted_calcs = 0
        deleted_comp = 0
        deleted_qnrs = 0
        qids_to_delete = [q["questionnaire_id"] for q in self.list_questionnaires(company=company)]
        with self.db.transaction() as conn:
            doc_params: list[Any] = [company]
            period_sql = ""
            if reporting_period:
                period_sql = " AND (COALESCE(reporting_period, '') = ? OR COALESCE(reporting_year, '') = ?)"
                doc_params.extend([reporting_period, reporting_period])

            doc_rows = conn.execute(
                f"SELECT document_id, file_path FROM documents WHERE LOWER(COALESCE(company, '')) = LOWER(?){period_sql};",
                doc_params,
            ).fetchall()
            removed_paths = [str(r["file_path"]) for r in doc_rows if r["file_path"]]

            cur_d = conn.execute(
                f"DELETE FROM documents WHERE LOWER(COALESCE(company, '')) = LOWER(?){period_sql};",
                doc_params,
            )
            deleted_docs = int(cur_d.rowcount or 0)

            calc_params: list[Any] = [company]
            calc_period_sql = ""
            if reporting_period:
                calc_period_sql = " AND COALESCE(reporting_year, '') = ?"
                calc_params.append(reporting_period)
            deleted_calcs = int(
                conn.execute(
                    f"DELETE FROM calculations WHERE LOWER(COALESCE(company, '')) = LOWER(?){calc_period_sql};",
                    calc_params,
                ).rowcount
                or 0
            )
            deleted_comp = int(
                conn.execute(
                    f"DELETE FROM compliance_results WHERE LOWER(COALESCE(company, '')) = LOWER(?){calc_period_sql};",
                    calc_params,
                ).rowcount
                or 0
            )
            if qids_to_delete and not reporting_period:
                ph = ",".join("?" for _ in qids_to_delete)
                deleted_qnrs = int(
                    conn.execute(
                        f"DELETE FROM questionnaires WHERE questionnaire_id IN ({ph});",
                        qids_to_delete,
                    ).rowcount
                    or 0
                )
            if not reporting_period:
                conn.execute(
                    "DELETE FROM workflow_runs WHERE LOWER(COALESCE(company, '')) = LOWER(?);",
                    (company,),
                )

        self.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                event_type="WORKSPACE_CLEARED",
                actor="workspace_manager",
                entity_type="workspace",
                entity_id=company,
                summary=f"Cleared workspace '{company}' ({reporting_period or 'All Periods'}): {deleted_docs} docs, {deleted_qnrs} qnrs, {deleted_calcs} calcs, {deleted_comp} compliance rows.",
            )
        )
        return {
            "deleted_documents": deleted_docs,
            "deleted_questionnaires": deleted_qnrs,
            "deleted_calculations": deleted_calcs,
            "deleted_compliance_results": deleted_comp,
            "removed_file_paths": removed_paths,
        }

    def reset_operational_workspace(self) -> dict[str, Any]:
        """Clear all user documents, questionnaires, answers, calculations, workflows, and logs while keeping seed tables."""
        tables_to_clear = (
            "approvals",
            "conflicts",
            "compliance_results",
            "calculations",
            "answers",
            "questions",
            "questionnaires",
            "agent_runs",
            "workflow_runs",
            "evidence",
            "documents",
            "audit_events",
        )
        counts: dict[str, int] = {}
        file_paths: list[str] = []
        with self.db.transaction() as conn:
            file_paths = [
                str(r["file_path"])
                for r in conn.execute("SELECT file_path FROM documents;").fetchall()
                if r["file_path"]
            ]
            for tbl in tables_to_clear:
                counts[tbl] = int(conn.execute(f"DELETE FROM {tbl};").rowcount or 0)
        return {"cleared_rows": counts, "removed_file_paths": file_paths}

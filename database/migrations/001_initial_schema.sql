-- EcoTrace AI Initial Schema (001)
-- Enforces foreign keys, unique constraints, indexes, timestamps, and FTS5 indexing.

PRAGMA foreign_keys = ON;

-- 1. documents
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    file_extension TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL CHECK (file_size_bytes > 0),
    file_hash TEXT NOT NULL UNIQUE,
    company TEXT,
    reporting_year TEXT,
    reporting_period TEXT,
    source_type TEXT NOT NULL DEFAULT 'uploaded_document',
    source_url TEXT,
    extraction_status TEXT NOT NULL DEFAULT 'PENDING',
    page_count INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(file_hash);
CREATE INDEX IF NOT EXISTS idx_documents_company_year ON documents(company, reporting_year);

-- 2. evidence
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    company TEXT,
    metric_name TEXT,
    metric_category TEXT,
    value_raw TEXT,
    value_numeric TEXT,
    unit TEXT,
    reporting_year TEXT,
    reporting_period TEXT,
    facility TEXT,
    organisational_boundary TEXT,
    source_type TEXT NOT NULL DEFAULT 'primary',
    source_url TEXT,
    source_document TEXT NOT NULL,
    page_number INTEGER,
    sheet_name TEXT,
    cell_reference TEXT,
    source_text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    embedding_ref TEXT,
    extraction_method TEXT NOT NULL,
    extraction_confidence REAL NOT NULL DEFAULT 0.0 CHECK (extraction_confidence >= 0.0 AND extraction_confidence <= 1.0),
    extraction_timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    document_hash TEXT NOT NULL,
    is_duplicate INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_evidence_doc ON evidence(document_id);
CREATE INDEX IF NOT EXISTS idx_evidence_filters ON evidence(company, metric_category, reporting_year, facility);
CREATE INDEX IF NOT EXISTS idx_evidence_metric ON evidence(metric_name);
CREATE INDEX IF NOT EXISTS idx_evidence_content_hash ON evidence(content_hash);

-- FTS5 virtual table for BM25 keyword retrieval over extracted evidence
CREATE VIRTUAL TABLE IF NOT EXISTS evidence_fts USING fts5(
    evidence_id UNINDEXED,
    metric_name,
    metric_category,
    company,
    source_document,
    source_text,
    content='evidence',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS trg_evidence_ai AFTER INSERT ON evidence BEGIN
    INSERT INTO evidence_fts(rowid, evidence_id, metric_name, metric_category, company, source_document, source_text)
    VALUES (new.rowid, new.evidence_id, COALESCE(new.metric_name, ''), COALESCE(new.metric_category, ''), COALESCE(new.company, ''), new.source_document, new.source_text);
END;

CREATE TRIGGER IF NOT EXISTS trg_evidence_ad AFTER DELETE ON evidence BEGIN
    INSERT INTO evidence_fts(evidence_fts, rowid, evidence_id, metric_name, metric_category, company, source_document, source_text)
    VALUES ('delete', old.rowid, old.evidence_id, COALESCE(old.metric_name, ''), COALESCE(old.metric_category, ''), COALESCE(old.company, ''), old.source_document, old.source_text);
END;

CREATE TRIGGER IF NOT EXISTS trg_evidence_au AFTER UPDATE ON evidence BEGIN
    INSERT INTO evidence_fts(evidence_fts, rowid, evidence_id, metric_name, metric_category, company, source_document, source_text)
    VALUES ('delete', old.rowid, old.evidence_id, COALESCE(old.metric_name, ''), COALESCE(old.metric_category, ''), COALESCE(old.company, ''), old.source_document, old.source_text);
    INSERT INTO evidence_fts(rowid, evidence_id, metric_name, metric_category, company, source_document, source_text)
    VALUES (new.rowid, new.evidence_id, COALESCE(new.metric_name, ''), COALESCE(new.metric_category, ''), COALESCE(new.company, ''), new.source_document, new.source_text);
END;

-- 3. questionnaires
CREATE TABLE IF NOT EXISTS questionnaires (
    questionnaire_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_filename TEXT,
    file_hash TEXT,
    total_questions INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- 4. questions
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    questionnaire_id TEXT NOT NULL REFERENCES questionnaires(questionnaire_id) ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    category TEXT NOT NULL,
    subcategory TEXT,
    metric_id TEXT,
    metric_name TEXT,
    question_type TEXT,
    question_text TEXT NOT NULL,
    expected_response_type TEXT,
    expected_unit TEXT,
    suggested_evidence TEXT,
    reporting_period TEXT,
    facility_or_boundary TEXT,
    applicability TEXT,
    priority TEXT,
    difficulty TEXT,
    mapped_metric TEXT,
    framework_indicator TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(questionnaire_id, question_id)
);

CREATE INDEX IF NOT EXISTS idx_questions_qnr ON questions(questionnaire_id);
CREATE INDEX IF NOT EXISTS idx_questions_category ON questions(category, subcategory);

-- 5. workflow_runs
CREATE TABLE IF NOT EXISTS workflow_runs (
    workflow_run_id TEXT PRIMARY KEY,
    objective TEXT NOT NULL,
    company TEXT,
    reporting_period TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    last_completed_agent TEXT,
    checkpoint_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_workflow_status ON workflow_runs(status, started_at);

-- 6. answers
CREATE TABLE IF NOT EXISTS answers (
    answer_id TEXT PRIMARY KEY,
    question_pk INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    workflow_run_id TEXT REFERENCES workflow_runs(workflow_run_id) ON DELETE SET NULL,
    answer_text TEXT NOT NULL,
    mapped_metric TEXT,
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    source_document TEXT,
    source_reference TEXT,
    reporting_period TEXT,
    retrieval_info_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL NOT NULL DEFAULT 0.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    status TEXT NOT NULL DEFAULT 'INSUFFICIENT_EVIDENCE',
    is_calculated INTEGER NOT NULL DEFAULT 0,
    is_locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_answers_question ON answers(question_pk);
CREATE INDEX IF NOT EXISTS idx_answers_workflow ON answers(workflow_run_id);
CREATE INDEX IF NOT EXISTS idx_answers_status ON answers(status);

-- 7. agent_registry
CREATE TABLE IF NOT EXISTS agent_registry (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL,
    input_schema_name TEXT NOT NULL,
    output_schema_name TEXT NOT NULL,
    dependencies_json TEXT NOT NULL DEFAULT '[]',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- 8. agent_runs
CREATE TABLE IF NOT EXISTS agent_runs (
    execution_id TEXT PRIMARY KEY,
    workflow_run_id TEXT NOT NULL REFERENCES workflow_runs(workflow_run_id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES agent_registry(agent_id) ON DELETE RESTRICT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    input_summary TEXT,
    output_reference TEXT,
    logs_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    token_usage INTEGER,
    estimated_cost_usd REAL,
    started_at TEXT,
    ended_at TEXT,
    duration_ms REAL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_agent_runs_wf ON agent_runs(workflow_run_id, agent_id);
CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status);

-- 9. emission_factors
CREATE TABLE IF NOT EXISTS emission_factors (
    factor_id TEXT PRIMARY KEY,
    factor_code TEXT NOT NULL,
    scope TEXT NOT NULL,
    category TEXT NOT NULL,
    activity_name TEXT NOT NULL,
    activity_unit TEXT NOT NULL,
    factor_value TEXT NOT NULL,
    factor_unit TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT 'Global',
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    version TEXT NOT NULL,
    valid_year TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(factor_code, version)
);

CREATE INDEX IF NOT EXISTS idx_factors_scope_cat ON emission_factors(scope, category);

-- 10. calculations
CREATE TABLE IF NOT EXISTS calculations (
    calculation_id TEXT PRIMARY KEY,
    workflow_run_id TEXT REFERENCES workflow_runs(workflow_run_id) ON DELETE SET NULL,
    factor_id TEXT REFERENCES emission_factors(factor_id) ON DELETE RESTRICT,
    scope TEXT NOT NULL,
    methodology TEXT NOT NULL,
    company TEXT,
    facility TEXT,
    organisational_boundary TEXT,
    reporting_year TEXT,
    activity_name TEXT NOT NULL,
    activity_value TEXT NOT NULL,
    original_unit TEXT NOT NULL,
    converted_value TEXT NOT NULL,
    converted_unit TEXT NOT NULL,
    emission_factor_value TEXT,
    factor_source TEXT,
    factor_version TEXT,
    formula TEXT NOT NULL,
    output_tco2e TEXT,
    status TEXT NOT NULL DEFAULT 'CALCULATED',
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_calc_wf ON calculations(workflow_run_id, scope);

-- 11. compliance_rules
CREATE TABLE IF NOT EXISTS compliance_rules (
    rule_id TEXT PRIMARY KEY,
    framework TEXT NOT NULL,
    rule_code TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    esg_category TEXT NOT NULL,
    required_metrics_json TEXT NOT NULL DEFAULT '[]',
    applicability_condition TEXT,
    materiality_required INTEGER NOT NULL DEFAULT 0,
    is_provisional INTEGER NOT NULL DEFAULT 0,
    authority_source TEXT NOT NULL,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(framework, rule_code, version)
);

-- 12. compliance_results
CREATE TABLE IF NOT EXISTS compliance_results (
    result_id TEXT PRIMARY KEY,
    workflow_run_id TEXT REFERENCES workflow_runs(workflow_run_id) ON DELETE SET NULL,
    rule_id TEXT NOT NULL REFERENCES compliance_rules(rule_id) ON DELETE CASCADE,
    company TEXT,
    reporting_year TEXT,
    classification TEXT NOT NULL,
    rationale TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_comp_res_wf ON compliance_results(workflow_run_id, classification);

-- 13. conflicts
CREATE TABLE IF NOT EXISTS conflicts (
    conflict_id TEXT PRIMARY KEY,
    workflow_run_id TEXT REFERENCES workflow_runs(workflow_run_id) ON DELETE SET NULL,
    question_pk INTEGER REFERENCES questions(id) ON DELETE SET NULL,
    metric_name TEXT NOT NULL,
    conflict_type TEXT NOT NULL,
    evidence_a_id TEXT NOT NULL REFERENCES evidence(evidence_id) ON DELETE CASCADE,
    evidence_b_id TEXT NOT NULL REFERENCES evidence(evidence_id) ON DELETE CASCADE,
    value_a TEXT,
    value_b TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'OPEN',
    resolved_value TEXT,
    resolution_notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_conflicts_status ON conflicts(status, conflict_type);

-- 14. approvals
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    target_type TEXT NOT NULL CHECK (target_type IN ('answer', 'conflict', 'calculation', 'compliance_result')),
    target_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('APPROVED', 'REJECTED', 'RESOLVED', 'ESCALATED')),
    reviewer_name TEXT NOT NULL,
    rationale TEXT NOT NULL,
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    new_state_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_approvals_target ON approvals(target_type, target_id);

-- 15. audit_events
CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    workflow_run_id TEXT REFERENCES workflow_runs(workflow_run_id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    entity_type TEXT,
    entity_id TEXT,
    summary TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_audit_wf ON audit_events(workflow_run_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_type ON audit_events(event_type);

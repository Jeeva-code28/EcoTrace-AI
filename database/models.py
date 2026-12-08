"""Typed Pydantic models mirroring EcoTrace AI SQLite tables."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class DocumentRecord(BaseModel):
    document_id: str
    filename: str
    original_filename: str
    file_extension: str
    file_path: str
    file_size_bytes: int
    file_hash: str
    company: str | None = None
    reporting_year: str | None = None
    reporting_period: str | None = None
    source_type: str = "uploaded_document"
    source_url: str | None = None
    extraction_status: str = "PENDING"
    page_count: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str | None = None
    updated_at: str | None = None


class EvidenceRecord(BaseModel):
    evidence_id: str
    document_id: str
    company: str | None = None
    metric_name: str | None = None
    metric_category: str | None = None
    value_raw: str | None = None
    value_numeric: str | None = None
    unit: str | None = None
    reporting_year: str | None = None
    reporting_period: str | None = None
    facility: str | None = None
    organisational_boundary: str | None = None
    source_type: str = "primary"
    source_url: str | None = None
    source_document: str
    page_number: int | None = None
    sheet_name: str | None = None
    cell_reference: str | None = None
    source_text: str
    content_hash: str
    embedding_ref: str | None = None
    extraction_method: str
    extraction_confidence: float = 0.0
    extraction_timestamp: str | None = None
    document_hash: str
    is_duplicate: bool = False


class QuestionnaireRecord(BaseModel):
    questionnaire_id: str
    name: str
    source_filename: str | None = None
    file_hash: str | None = None
    total_questions: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class QuestionRecord(BaseModel):
    id: int | None = None
    questionnaire_id: str
    question_id: str
    category: str
    subcategory: str | None = None
    metric_id: str | None = None
    metric_name: str | None = None
    question_type: str | None = None
    question_text: str
    expected_response_type: str | None = None
    expected_unit: str | None = None
    suggested_evidence: str | None = None
    reporting_period: str | None = None
    facility_or_boundary: str | None = None
    applicability: str | None = None
    priority: str | None = None
    difficulty: str | None = None
    mapped_metric: str | None = None
    framework_indicator: str | None = None


class AnswerRecord(BaseModel):
    answer_id: str
    question_pk: int
    workflow_run_id: str | None = None
    answer_text: str
    mapped_metric: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    source_document: str | None = None
    source_reference: str | None = None
    reporting_period: str | None = None
    retrieval_info: dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.0
    status: str = "INSUFFICIENT_EVIDENCE"
    is_calculated: bool = False
    is_locked: bool = False


class WorkflowRunRecord(BaseModel):
    workflow_run_id: str
    objective: str
    company: str | None = None
    reporting_period: str | None = None
    status: str = "PENDING"
    last_completed_agent: str | None = None
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class AgentRegistryRecord(BaseModel):
    agent_id: str
    name: str
    description: str
    input_schema_name: str
    output_schema_name: str
    dependencies: list[str] = Field(default_factory=list)
    is_active: bool = True


class AgentRunRecord(BaseModel):
    execution_id: str
    workflow_run_id: str
    agent_id: str
    status: str = "PENDING"
    input_summary: str | None = None
    output_reference: str | None = None
    logs: list[str] = Field(default_factory=list)
    error_message: str | None = None
    retry_count: int = 0
    token_usage: int | None = None
    estimated_cost_usd: float | None = None
    started_at: str | None = None
    ended_at: str | None = None
    duration_ms: float | None = None


class EmissionFactorRecord(BaseModel):
    factor_id: str
    factor_code: str
    scope: str
    category: str
    activity_name: str
    activity_unit: str
    factor_value: str
    factor_unit: str
    region: str = "Global"
    source_name: str
    source_url: str
    version: str
    valid_year: str | None = None


class CalculationRecord(BaseModel):
    calculation_id: str
    workflow_run_id: str | None = None
    factor_id: str | None = None
    scope: str
    methodology: str
    company: str | None = None
    facility: str | None = None
    organisational_boundary: str | None = None
    reporting_year: str | None = None
    activity_name: str
    activity_value: str
    original_unit: str
    converted_value: str
    converted_unit: str
    emission_factor_value: str | None = None
    factor_source: str | None = None
    factor_version: str | None = None
    formula: str
    output_tco2e: str | None = None
    status: str = "CALCULATED"
    evidence_ids: list[str] = Field(default_factory=list)


class ComplianceRuleRecord(BaseModel):
    rule_id: str
    framework: str
    rule_code: str
    title: str
    description: str
    esg_category: str
    required_metrics: list[str] = Field(default_factory=list)
    applicability_condition: str | None = None
    materiality_required: bool = False
    is_provisional: bool = False
    authority_source: str
    version: str


class ComplianceResultRecord(BaseModel):
    result_id: str
    workflow_run_id: str | None = None
    rule_id: str
    company: str | None = None
    reporting_year: str | None = None
    classification: str
    rationale: str
    evidence_ids: list[str] = Field(default_factory=list)


class ConflictRecord(BaseModel):
    conflict_id: str
    workflow_run_id: str | None = None
    question_pk: int | None = None
    metric_name: str
    conflict_type: str
    evidence_a_id: str
    evidence_b_id: str
    value_a: str | None = None
    value_b: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    status: str = "OPEN"
    resolved_value: str | None = None
    resolution_notes: str | None = None


class ApprovalRecord(BaseModel):
    approval_id: str
    target_type: str
    target_id: str
    decision: str
    reviewer_name: str
    rationale: str
    previous_state: dict[str, Any] = Field(default_factory=dict)
    new_state: dict[str, Any] = Field(default_factory=dict)


class AuditEventRecord(BaseModel):
    event_id: str
    workflow_run_id: str | None = None
    event_type: str
    actor: str
    entity_type: str | None = None
    entity_id: str | None = None
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)

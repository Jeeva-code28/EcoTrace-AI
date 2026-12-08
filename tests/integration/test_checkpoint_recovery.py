"""Stage 4 & Stage 7 integration tests: 12-agent execution, checkpoints, fault injection, and recovery."""

from __future__ import annotations

from pathlib import Path
import openpyxl

from core.config import Settings
from database import DatabaseManager, EcoTraceRepository
from services import QuestionnaireService, WorkflowService


def _create_demo_xlsx(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ESG_Metrics"
    ws.append(["Metric", "Value", "Unit"])
    ws.append(["Purchased Electricity", 100, "MWh"])
    ws.append(["Scope 1 GHG emissions", 45, "tCO2e"])
    wb.save(path)
    return path


def test_12_agent_workflow_and_controlled_fault_recovery(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        ENVIRONMENT="development",
        ENABLE_FAULT_INJECTION=True,
        DATABASE_PATH=str(tmp_path / "wf_recovery.db"),
        FASTEMBED_CACHE_PATH=str(tmp_path / "model_cache"),
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    xlsx_path = _create_demo_xlsx(tmp_path / "demo_metrics.xlsx")
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    qnr_csv = (
        "question_id,category,metric_name,question_text,expected_unit\n"
        "Q-1,Environmental,Electricity consumption,What is total purchased electricity consumption?,MWh\n"
        "Q-2,Governance,Board oversight,Is board ESG oversight disclosed?,narrative\n"
    ).encode("utf-8")
    imp = q_svc.import_bytes("mini_qnr.csv", qnr_csv)

    wf_svc = WorkflowService(settings, db, repo)

    # 1. Fault injection with automatic retry (max_retries_per_agent=1)
    auto_out = wf_svc.run_workflow(
        objective="DemoCo FY24 ESG Assessment",
        company="DemoCo",
        reporting_year="2024",
        questionnaire_id=imp.questionnaire_id,
        document_paths=[xlsx_path],
        enable_semantic=False,
        max_retries_per_agent=1,
        fault_injection_agent="calculation",
    )
    assert auto_out.final_status == "COMPLETED"
    runs = wf_svc.get_agent_runs(auto_out.workflow_run_id)
    calc_runs = [r for r in runs if r["agent_id"] == "calculation"]
    assert len(calc_runs) == 2
    assert calc_runs[0]["status"] == "FAILED"
    assert "FAULT_INJECTION" in (calc_runs[0]["error_message"] or "")
    assert calc_runs[1]["status"] == "COMPLETED"
    assert calc_runs[1]["retry_count"] == 1
    assert len({r["agent_id"] for r in runs}) == 12

    # 2. Halt on failure (max_retries_per_agent=0), then resume from persisted checkpoint
    halted_out = wf_svc.run_workflow(
        objective="Checkpoint Resume Test",
        company="DemoCo",
        reporting_year="2024",
        questionnaire_id=imp.questionnaire_id,
        enable_semantic=False,
        max_retries_per_agent=0,
        fault_injection_agent="compliance",
    )
    assert halted_out.final_status == "FAILED"
    assert "compliance" in halted_out.failed_agents

    resumed_out = wf_svc.resume_workflow(
        halted_out.workflow_run_id,
        questionnaire_id=imp.questionnaire_id,
        enable_semantic=False,
    )
    assert resumed_out.final_status == "COMPLETED"
    # Completed agents before compliance were skipped from checkpoint; only compliance, verification, report_generation ran
    assert resumed_out.executed_agents == ["compliance", "verification", "report_generation"]

    # Verify audit trail recorded checkpoint saves and retry/failure events
    events = wf_svc.list_audit_events(halted_out.workflow_run_id)
    event_types = {e["event_type"] for e in events}
    assert "WORKFLOW_STARTED" in event_types
    assert "CHECKPOINT_SAVED" in event_types
    assert "WORKFLOW_FAILED" in event_types

    # Cleanup generated files in uploads/reports created during test
    for doc in repo.list_documents():
        Path(doc["file_path"]).unlink(missing_ok=True)

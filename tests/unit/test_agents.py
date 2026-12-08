"""Stage 4 tests: all 12 agents registered, typed I/O validation, real execution, and failure handling."""

from __future__ import annotations

from pathlib import Path

from agents import AgentContext, AgentStatus, build_default_registry
from core.config import Settings
from database import DatabaseManager, EcoTraceRepository, new_id

EXPECTED_AGENT_IDS = {
    "orchestrator",
    "planner",
    "research",
    "web_search",
    "web_scraping",
    "document_extraction",
    "esg_mapping",
    "rag",
    "calculation",
    "compliance",
    "verification",
    "report_generation",
}


def test_all_twelve_agents_registered_and_synced(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "reg.db")
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    registry = build_default_registry()
    agents = registry.list_agents()
    assert len(agents) == 12
    assert {a.agent_id for a in agents} == EXPECTED_AGENT_IDS

    synced = registry.sync_to_db(repo)
    assert synced == 12

    order = registry.execution_order()
    assert order[0] == "orchestrator"
    assert order[-1] == "report_generation"


def test_agent_schema_validation_and_failure_recording(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        DATABASE_PATH=str(tmp_path / "agent_err.db"),
    )
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)
    registry = build_default_registry()

    ctx = AgentContext(
        workflow_run_id=new_id("wf"),
        settings=settings,
        db=db,
        repo=repo,
    )
    # Planner requires 'objective' (str) -> invalid input must fail honestly, never fake success
    planner = registry.get("planner")
    bad_res = planner.execute({}, ctx)
    assert bad_res.status == AgentStatus.FAILED
    assert bad_res.error_message is not None
    assert "ValidationError" in bad_res.error_message

    good_res = planner.execute({"objective": "Assess FY24 ESG disclosures"}, ctx)
    assert good_res.status == AgentStatus.COMPLETED
    assert len(good_res.output_data["task_sequence"]) == 10

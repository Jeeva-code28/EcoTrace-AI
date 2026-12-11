"""Comprehensive Part 3-6 Audit Tests for all 12 EcoTrace AI Agents, E2E 500Q Flow, and 8 Fault Scenarios."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest
import requests

from agents import (
    AgentContext,
    AgentRegistry,
    AgentStatus,
    build_default_registry,
)
from core.config import PROJECT_ROOT, Settings
from core.exceptions import AgentExecutionError
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import AnswerRecord, DocumentRecord, EvidenceRecord, QuestionRecord, QuestionnaireRecord
from services import QuestionnaireService, WorkflowService
from services.demo_loader import load_public_demo_dataset


def _make_env(tmp_path: Path, *, name: str = "audit.db", enable_web: bool = False) -> tuple[Settings, DatabaseManager, EcoTraceRepository]:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        ENABLE_WEB_SEARCH=enable_web,
        ENVIRONMENT="development",
        ENABLE_FAULT_INJECTION=True,
        DATABASE_PATH=str(tmp_path / name),
        FASTEMBED_CACHE_PATH=str(PROJECT_ROOT / "data" / "processed" / "model_cache"),
    )
    settings.ensure_runtime_directories()
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)
    return settings, db, repo


def test_part3_registry_integrity_and_cycle_guard() -> None:
    reg = build_default_registry()
    assert len(reg.list_agents()) == 12
    # Duplicate registration rejected
    with pytest.raises(AgentExecutionError):
        reg.register(reg.get("planner"))

    # Cycle detection
    cyc_reg = AgentRegistry()
    p = reg.get("planner")
    p_orig_deps = p.dependencies
    try:
        p.dependencies = ("research",)
        r = reg.get("research")
        r_orig = r.dependencies
        r.dependencies = ("planner",)
        cyc_reg.register(p)
        cyc_reg.register(r)
        with pytest.raises(AgentExecutionError):
            cyc_reg.execution_order()
    finally:
        p.dependencies = p_orig_deps
        r.dependencies = r_orig  # type: ignore[possibly-undefined]


def test_part4_agents_1_to_3_orchestrator_planner_research(tmp_path: Path) -> None:
    settings, db, repo = _make_env(tmp_path)
    wf_svc = WorkflowService(settings, db, repo)

    # Agent 1: Missing/empty objective rejected cleanly
    with pytest.raises(Exception):
        wf_svc.run_workflow(objective="   ")

    # Agent 2: Planner with real ESG objective
    planner = wf_svc.registry.get("planner")
    ctx = AgentContext(workflow_run_id=new_id("wf"), settings=settings, db=db, repo=repo)
    p_res = planner.execute(
        {"objective": "Analyse this company's sustainability report and answer the uploaded ESG questionnaire.", "has_questionnaire": True},
        ctx,
    )
    assert p_res.status == AgentStatus.COMPLETED
    assert "Environmental" in p_res.output_data["target_categories"]
    assert "esg_mapping" not in p_res.output_data["skipped_agents"]

    # Planner skips esg_mapping & rag when no questionnaire exists
    p_no_q = planner.execute({"objective": "Audit GHG emissions only", "has_questionnaire": False}, ctx)
    assert "esg_mapping" in p_no_q.output_data["skipped_agents"]
    assert "rag" in p_no_q.output_data["skipped_agents"]

    # Agent 3: Research on electricity, water, emissions, diversity
    research = wf_svc.registry.get("research")
    r_res = research.execute(
        {"company": "AcmeCorp", "reporting_year": "2024", "focus_topics": ["electricity", "water", "emissions", "diversity"]},
        ctx,
    )
    assert r_res.status == AgentStatus.COMPLETED
    assert len(r_res.output_data["missing_metrics"]) >= 4
    assert any(req["esg_category"] == "Social" for req in r_res.output_data["requirements"])
    assert len(r_res.output_data["suggested_queries"]) >= 1

    # Agent 1: Repeated workflow runs get independent IDs
    out1 = wf_svc.run_workflow(objective="Run 1", enable_semantic=False)
    out2 = wf_svc.run_workflow(objective="Run 2", enable_semantic=False)
    assert out1.workflow_run_id != out2.workflow_run_id
    assert out1.final_status == "COMPLETED" and out2.final_status == "COMPLETED"


def test_part4_agents_4_and_5_web_search_and_scraping(tmp_path: Path) -> None:
    # A. Disabled web search reports capability_available=False, never fabricates
    settings_off, db, repo = _make_env(tmp_path, name="web_off.db", enable_web=False)
    reg = build_default_registry()
    ctx_off = AgentContext(workflow_run_id=new_id("wf"), settings=settings_off, db=db, repo=repo)
    ws = reg.get("web_search")
    off_res = ws.execute({"queries": ["Infosys BRSR 2024"]}, ctx_off)
    assert off_res.status == AgentStatus.SKIPPED
    assert off_res.output_data["capability_available"] is False
    assert off_res.output_data["results"] == []

    # B. Enabled web search: empty query, dedup + official/secondary, network failure
    settings_on, db2, repo2 = _make_env(tmp_path, name="web_on.db", enable_web=True)
    ctx_on = AgentContext(workflow_run_id=new_id("wf"), settings=settings_on, db=db2, repo=repo2, company="AcmeCorp")
    empty_q = ws.execute({"queries": ["   "]}, ctx_on)
    assert empty_q.status == AgentStatus.SKIPPED

    class _FakeDDGS:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def text(self, q, max_results=5):
            return [
                {"title": "AcmeCorp ESG Report", "href": "https://www.acmecorp.com/esg.html", "body": "Scope 1", "date": "2024-06-01"},
                {"title": "AcmeCorp Duplicate", "href": "https://www.acmecorp.com/esg.html", "body": "Scope 1"},
                {"title": "News Article", "href": "https://news.example.org/acme", "body": "Summary"},
            ]

    fake_mod = types.ModuleType("ddgs")
    fake_mod.DDGS = _FakeDDGS  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"ddgs": fake_mod}):
        ok_ws = ws.execute({"queries": ["AcmeCorp ESG"], "company": "AcmeCorp"}, ctx_on)
    assert ok_ws.status == AgentStatus.COMPLETED
    assert len(ok_ws.output_data["results"]) == 2  # deduplicated
    assert ok_ws.output_data["results"][0]["source_tier"] == "official"
    assert ok_ws.output_data["results"][1]["source_tier"] == "secondary"

    class _FailDDGS:
        def __enter__(self):
            raise ConnectionError("DNS blocked")
        def __exit__(self, *args):
            return False

    fake_fail = types.ModuleType("ddgs")
    fake_fail.DDGS = _FailDDGS  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"ddgs": fake_fail}):
        net_fail = ws.execute({"queries": ["AcmeCorp ESG"], "raise_on_network_error": True}, ctx_on)
    assert net_fail.status == AgentStatus.FAILED
    assert "WebSearch provider failed" in (net_fail.error_message or "")

    # Agent 5: Scraping (HTML + pagination, invalid URL, HTTP error, timeout, empty page, JS-SPA, robots)
    scraper = reg.get("web_scraping")

    class _Resp:
        def __init__(self, status_code: int, text: str) -> None:
            self.status_code = status_code
            self.text = text
        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                err = requests.HTTPError(f"HTTP {self.status_code}")
                err.response = self  # type: ignore[assignment]
                raise err

    def _fake_get(url: str, timeout: float = 10.0, headers=None):
        if url.endswith("/robots.txt"):
            if "blocked.example" in url:
                return _Resp(200, "User-agent: *\nDisallow: /private")
            return _Resp(404, "")
        if "timeout.example" in url:
            raise requests.Timeout("timed out")
        if "err404.example" in url:
            return _Resp(404, "Not Found")
        if "empty.example" in url:
            return _Resp(200, "<html><body>   </body></html>")
        if "spa.example" in url:
            return _Resp(200, "<html><body><div id='root'></div><script src='app.js'></script></body></html>")
        if "page=2" in url:
            return _Resp(200, "<html><body><p>" + ("Page 2 sustainability metrics data. " * 10) + "</p></body></html>")
        return _Resp(
            200,
            "<html><body><nav>Menu</nav><main><p>"
            + ("AcmeCorp Scope 1 emissions were 500 tCO2e in FY 2024. " * 6)
            + "</p><a rel='next' href='/esg?page=2'>Next</a></main></body></html>",
        )

    with patch("agents.web_scraping.requests.get", side_effect=_fake_get):
        sc_res = scraper.execute(
            {
                "urls": [
                    "https://good.example/esg",
                    "ftp://bad.example/file",
                    "https://blocked.example/private",
                    "https://err404.example/missing",
                    "https://timeout.example/slow",
                ],
                "rate_limit_seconds": 0.0,
            },
            ctx_on,
        )
        sc_res2 = scraper.execute(
            {"urls": ["https://empty.example/", "https://spa.example/"], "rate_limit_seconds": 0.0},
            ctx_on,
        )

    statuses = {p["url"]: p for p in sc_res.output_data["pages"] + sc_res2.output_data["pages"]}
    assert statuses["https://good.example/esg"]["status"] == "EXTRACTED"
    assert statuses["https://good.example/esg"]["pages_fetched"] == 2
    assert statuses["ftp://bad.example/file"]["status"] == "INVALID_URL"
    assert statuses["https://blocked.example/private"]["status"] == "BLOCKED_BY_ROBOTS"
    assert statuses["https://err404.example/missing"]["status"] == "HTTP_ERROR"
    assert statuses["https://timeout.example/slow"]["status"] == "TIMEOUT"
    assert statuses["https://empty.example/"]["status"] == "EMPTY_PAGE"
    assert statuses["https://spa.example/"]["status"] == "JS_RENDERING_REQUIRED"


def test_part4_agent7_esg_mapping_separation_and_semantic(tmp_path: Path) -> None:
    settings, db, repo = _make_env(tmp_path)
    reg = build_default_registry()
    ctx = AgentContext(workflow_run_id=new_id("wf"), settings=settings, db=db, repo=repo, enable_semantic=True)
    mapper_agent = reg.get("esg_mapping")

    res = mapper_agent.execute(
        {
            "questions_inline": [
                {"question_id": "E1", "question_text": "What is the total electricity consumption?", "expected_unit": "MWh"},
                {"question_id": "E2", "question_text": "Report the total purchased electrical energy.", "expected_unit": "MWh"},
                {"question_id": "E3", "question_text": "What was the organisation's electricity usage?", "expected_unit": "kWh"},
                {"question_id": "W1", "question_text": "Report total water withdrawal during the year.", "expected_unit": "KL"},
                {"question_id": "W2", "question_text": "Report total water consumption during the year.", "expected_unit": "KL"},
                {"question_id": "W3", "question_text": "Report total water discharge during the year.", "expected_unit": "KL"},
                {"question_id": "S1", "question_text": "Report Scope 1 GHG emissions.", "expected_unit": "tCO2e"},
                {"question_id": "S2", "question_text": "Report Scope 2 GHG emissions.", "expected_unit": "tCO2e"},
                {"question_id": "UNK", "question_text": "Describe favorite office snacks.", "expected_unit": ""},
            ]
        },
        ctx,
    )
    assert res.status == AgentStatus.COMPLETED
    assert res.output_data["mapping_method"] == "rules+fastembed"
    by_id = {m["question_id"]: m for m in res.output_data["mappings"]}
    assert by_id["E1"]["mapped_metric"] == "Electricity consumption"
    assert by_id["E2"]["mapped_metric"] == "Electricity consumption"
    assert by_id["E3"]["mapped_metric"] == "Electricity consumption"
    assert by_id["W1"]["mapped_metric"] == "Water withdrawal"
    assert by_id["W2"]["mapped_metric"] == "Water consumption"
    assert by_id["W3"]["mapped_metric"] == "Water discharge"
    assert by_id["S1"]["mapped_metric"] == "Scope 1 GHG emissions"
    assert by_id["S2"]["mapped_metric"] == "Scope 2 GHG emissions"
    assert by_id["UNK"]["mapped_metric"] is None


def test_part4_agents_9_and_11_calculation_and_citation_relevance(tmp_path: Path) -> None:
    settings, db, repo = _make_env(tmp_path)
    reg = build_default_registry()
    ctx = AgentContext(workflow_run_id=new_id("wf"), settings=settings, db=db, repo=repo, company="DemoCo", reporting_year="2024")
    repo.create_workflow_run(
        __import__("database.models", fromlist=["WorkflowRunRecord"]).WorkflowRunRecord(
            workflow_run_id=ctx.workflow_run_id,
            objective="Test calc and verification",
        )
    )

    calc_agent = reg.get("calculation")
    c_res = calc_agent.execute(
        {
            "activities": [
                {"scope": "Scope 1", "activity_name": "Natural Gas", "activity_value": "10000", "activity_unit": "kWh", "factor_code": "UK_DESNZ_2024_NATGAS"},
                {"scope": "Scope 2", "activity_name": "Grid Electricity", "activity_value": "100", "activity_unit": "MWh", "factor_code": "IN_GRID_CEA_V20", "methodology": "location-based"},
                {"scope": "Scope 2", "activity_name": "Grid Electricity", "activity_value": "100", "activity_unit": "MWh", "methodology": "market-based"},  # missing contractual -> INSUFFICIENT_FACTOR_DATA
                {"scope": "Scope 3", "activity_name": "National Rail Travel", "activity_value": "10000", "activity_unit": "passenger-km", "factor_code": "UK_DESNZ_2024_RAIL"},
                {"scope": "Scope 1", "activity_name": "Invalid Negative", "activity_value": "-5", "activity_unit": "litres", "factor_code": "UK_DESNZ_2024_DIESEL"},
                {"scope": "Scope 1", "activity_name": "Incompatible Unit", "activity_value": "50", "activity_unit": "KL", "factor_code": "UK_DESNZ_2024_NATGAS"},
            ]
        },
        ctx,
    )
    assert c_res.status == AgentStatus.COMPLETED
    assert c_res.output_data["calculated_count"] == 3
    assert c_res.output_data["insufficient_factor_count"] == 1
    assert c_res.output_data["error_count"] == 2

    # Agent 11: test citation-to-answer mismatch rejection & calculation reproducibility
    doc = DocumentRecord(
        document_id=new_id("doc"),
        filename="d.pdf",
        original_filename="d.pdf",
        file_extension=".pdf",
        file_path=str(tmp_path / "d.pdf"),
        file_size_bytes=100,
        file_hash=compute_sha256_bytes(b"d_doc"),
        company="DemoCo",
        reporting_year="2024",
    )
    repo.insert_document(doc)
    ev = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        company="DemoCo",
        metric_name="Board governance & oversight",
        reporting_year="2024",
        source_document="d.pdf",
        page_number=1,
        source_text="Board ESG Committee oversees climate goals.",
        content_hash=compute_sha256_bytes(b"d_ev"),
        extraction_method="pypdf_digital",
        document_hash=doc.file_hash,
    )
    repo.insert_evidence_batch([ev])

    qnr = QuestionnaireRecord(questionnaire_id=new_id("qnr"), name="Ver QNR", total_questions=1)
    q1 = QuestionRecord(questionnaire_id=qnr.questionnaire_id, question_id="Q-MISMATCH", category="Environmental", question_text="Water withdrawal?")
    repo.create_questionnaire_with_questions(qnr, [q1])
    q_pk = repo.list_questions(qnr.questionnaire_id)[0]["id"]
    bad_ans = AnswerRecord(
        answer_id=new_id("ans"),
        question_pk=q_pk,
        workflow_run_id=ctx.workflow_run_id,
        answer_text="Total freshwater withdrawal was 45,000 KL.",
        evidence_ids=[ev.evidence_id],
        source_document="d.pdf",
        source_reference="d.pdf · Page 1",
        status="NEEDS_REVIEW",
    )
    repo.upsert_answer(bad_ans)

    ver_agent = reg.get("verification")
    v_res = ver_agent.execute({"questionnaire_id": qnr.questionnaire_id}, ctx)
    assert v_res.status == AgentStatus.COMPLETED
    assert v_res.output_data["citations_failed"] == 1
    assert v_res.output_data["calculations_reproducible"] == 3


def test_part5_and_part6_e2e_500q_workflow_and_8_fault_scenarios(tmp_path: Path) -> None:
    settings, db, repo = _make_env(tmp_path, name="e2e.db")
    demo = load_public_demo_dataset(settings, db, repo)
    qid = demo["questionnaire_id"]
    wf_svc = WorkflowService(settings, db, repo)

    # Full 12-agent pipeline across 25, 100, 300, and 500 questions
    for n_q in (25, 100, 300, 500):
        out = wf_svc.run_workflow(
            objective="Analyse Infosys public ESG disclosures and answer the 500-row questionnaire.",
            company="Infosys (Public Demo)",
            reporting_year="2023",
            reporting_period="FY 2022-23",
            questionnaire_id=qid,
            enable_semantic=False,
            max_questions=n_q,
        )
        assert out.final_status == "COMPLETED"
        runs = wf_svc.get_agent_runs(out.workflow_run_id)
        assert len({r["agent_id"] for r in runs}) == 12

    # Part 6: Fault recovery across core pipeline agents (isolated test DB)
    for agent_id in ("web_search", "web_scraping", "document_extraction", "calculation", "report_generation"):
        res_out = wf_svc.run_workflow(
            objective=f"Fault recovery test for {agent_id}",
            company="Infosys (Public Demo)",
            reporting_year="2023",
            questionnaire_id=qid,
            enable_semantic=False,
            max_questions=10,
            max_retries_per_agent=1,
            fault_injection_agent=agent_id,
        )
        assert res_out.final_status == "COMPLETED"
        runs = wf_svc.get_agent_runs(res_out.workflow_run_id)
        failed_runs = [r for r in runs if r["agent_id"] == agent_id and r["status"] == "FAILED"]
        ok_runs = [r for r in runs if r["agent_id"] == agent_id and r["status"] in {"COMPLETED", "SKIPPED"}]
        assert len(failed_runs) == 1
        assert len(ok_runs) == 1
        assert ok_runs[0]["retry_count"] == 1

    # Part 6 #4 & #5: Embedding unavailability fallback & Gemini 429 quota exhaustion fallback
    from pydantic import SecretStr
    from database.models import WorkflowRunRecord
    from services.llm_service import GeminiClientService

    reg = build_default_registry()
    rag_agent = reg.get("rag")
    deg_wf_id = new_id("wf")
    repo.create_workflow_run(WorkflowRunRecord(workflow_run_id=deg_wf_id, objective="Degraded mode test"))
    with patch("retrieval.embeddings.EmbeddingService._ensure_model", return_value=False):
        ctx_deg = AgentContext(
            workflow_run_id=deg_wf_id,
            settings=settings,
            db=db,
            repo=repo,
            questionnaire_id=qid,
            enable_semantic=True,
        )
        rag_deg = rag_agent.execute({"questionnaire_id": qid, "max_questions": 5}, ctx_deg)
    assert rag_deg.status == AgentStatus.COMPLETED
    assert rag_deg.output_data["degraded_mode"] is True
    assert rag_deg.output_data["retrieval_mode"] == "keyword (FTS5)"

    s_quota = settings.model_copy(update={"gemini_api_key": SecretStr("AQ.FakeTestKeyValue1234567890123456"), "enable_llm": True})
    llm = GeminiClientService(s_quota)
    with patch("google.genai.Client") as mock_client:
        mock_client.return_value.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
        llm_res = llm.synthesize_grounded_answer(
            question_text="Scope 1?",
            expected_unit="tCO2e",
            evidence_snippets=[{"evidence_id": "e1", "source_document": "d.pdf", "source_text": "8593 tCO2e"}],
            max_retries=1,
        )
    assert llm_res.parsed is None
    assert "429" in (llm_res.error or "")

    # Part 6 #7: Database error handling on non-existent workflow resume
    with pytest.raises(ValueError):
        wf_svc.resume_workflow("wf_missing_id")

    for d in repo.list_documents():
        Path(d["file_path"]).unlink(missing_ok=True)

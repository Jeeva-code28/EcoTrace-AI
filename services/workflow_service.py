"""Application service for launching, monitoring, and resuming 12-agent ESG workflows."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agents import AgentContext, OrchestratorAgent, OrchestratorInput, OrchestratorOutput, build_default_registry
from core.config import Settings
from database import DatabaseManager, EcoTraceRepository, new_id


class WorkflowService:
    """Connects UI/CLI requests to the 12-agent Orchestrator and observability queries."""

    def __init__(self, settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.settings = settings
        self.db = db
        self.repo = repo
        self.registry = build_default_registry()
        self.registry.sync_to_db(repo)

    def run_workflow(
        self,
        *,
        objective: str,
        company: str | None = None,
        reporting_year: str | None = None,
        reporting_period: str | None = None,
        questionnaire_id: str | None = None,
        document_paths: list[Path] | None = None,
        web_queries: list[str] | None = None,
        web_urls: list[str] | None = None,
        enable_semantic: bool = True,
        use_llm: bool = False,
        max_questions: int | None = None,
        max_retries_per_agent: int = 1,
        fault_injection_agent: str | None = None,
    ) -> OrchestratorOutput:
        wf_id = new_id("wf")
        ctx = AgentContext(
            workflow_run_id=wf_id,
            settings=self.settings,
            db=self.db,
            repo=self.repo,
            company=company,
            reporting_year=reporting_year,
            reporting_period=reporting_period,
            questionnaire_id=questionnaire_id,
            document_paths=list(document_paths or []),
            web_queries=list(web_queries or []),
            web_urls=list(web_urls or []),
            enable_semantic=enable_semantic,
            use_llm=use_llm,
            fault_injection_agent=fault_injection_agent,
        )
        orchestrator: OrchestratorAgent = self.registry.get("orchestrator")  # type: ignore[assignment]
        out, _logs, _tokens = orchestrator.run(
            OrchestratorInput(
                objective=objective,
                questionnaire_id=questionnaire_id,
                max_questions=max_questions,
                max_retries_per_agent=max_retries_per_agent,
                resume_from_checkpoint=False,
            ),
            ctx,
        )
        return out

    def resume_workflow(
        self,
        workflow_run_id: str,
        *,
        questionnaire_id: str | None = None,
        enable_semantic: bool = True,
        use_llm: bool = False,
        max_questions: int | None = None,
    ) -> OrchestratorOutput:
        with self.db.transaction() as conn:
            wf_row = conn.execute(
                "SELECT * FROM workflow_runs WHERE workflow_run_id = ?;", (workflow_run_id,)
            ).fetchone()
        if not wf_row:
            raise ValueError(f"Workflow run '{workflow_run_id}' not found.")

        cp = json.loads(wf_row["checkpoint_json"] or "{}") if wf_row["checkpoint_json"] else {}
        effective_qid = questionnaire_id or cp.get("questionnaire_id")
        ctx = AgentContext(
            workflow_run_id=workflow_run_id,
            settings=self.settings,
            db=self.db,
            repo=self.repo,
            company=wf_row["company"],
            reporting_year=cp.get("reporting_year"),
            reporting_period=wf_row["reporting_period"],
            questionnaire_id=effective_qid,
            enable_semantic=enable_semantic,
            use_llm=use_llm,
        )
        orchestrator: OrchestratorAgent = self.registry.get("orchestrator")  # type: ignore[assignment]
        out, _logs, _tokens = orchestrator.run(
            OrchestratorInput(
                objective=wf_row["objective"],
                questionnaire_id=effective_qid,
                max_questions=max_questions,
                max_retries_per_agent=1,
                resume_from_checkpoint=True,
            ),
            ctx,
        )
        return out

    def list_workflows(self, limit: int = 25, *, company: str | None = None) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            if company:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs WHERE LOWER(COALESCE(company, '')) = LOWER(?) ORDER BY created_at DESC LIMIT ?;",
                    (company, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs ORDER BY created_at DESC LIMIT ?;", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    def get_agent_runs(
        self,
        workflow_run_id: str | None = None,
        *,
        company: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            if workflow_run_id:
                rows = conn.execute(
                    "SELECT * FROM agent_runs WHERE workflow_run_id = ? ORDER BY created_at ASC, rowid ASC;",
                    (workflow_run_id,),
                ).fetchall()
            elif company:
                rows = conn.execute(
                    """
                    SELECT ar.*
                    FROM agent_runs ar
                    JOIN workflow_runs wf ON wf.workflow_run_id = ar.workflow_run_id
                    WHERE LOWER(COALESCE(wf.company, '')) = LOWER(?)
                    ORDER BY ar.created_at DESC
                    LIMIT 200;
                    """,
                    (company,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_runs ORDER BY created_at DESC LIMIT 200;"
                ).fetchall()
        return [dict(r) for r in rows]

    def list_registered_agents(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT * FROM agent_registry ORDER BY rowid ASC;").fetchall()
        return [dict(r) for r in rows]

    def list_audit_events(
        self,
        workflow_run_id: str | None = None,
        limit: int = 200,
        *,
        company: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            if workflow_run_id:
                rows = conn.execute(
                    "SELECT * FROM audit_events WHERE workflow_run_id = ? ORDER BY created_at DESC LIMIT ?;",
                    (workflow_run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_events ORDER BY created_at DESC LIMIT ?;",
                    (limit * 4 if company else limit,),
                ).fetchall()
                if company:
                    c_low = company.strip().lower()
                    wf_ids = {
                        r["workflow_run_id"]
                        for r in conn.execute(
                            "SELECT workflow_run_id FROM workflow_runs WHERE LOWER(COALESCE(company, '')) = ?;",
                            (c_low,),
                        ).fetchall()
                    }
                    doc_ids = {
                        r["document_id"]
                        for r in conn.execute(
                            "SELECT document_id FROM documents WHERE LOWER(COALESCE(company, '')) = ?;",
                            (c_low,),
                        ).fetchall()
                    }
                    q_ids = {q["questionnaire_id"] for q in self.repo.list_questionnaires(company=company)}
                    calc_ids = {
                        r["calculation_id"]
                        for r in conn.execute(
                            "SELECT calculation_id FROM calculations WHERE LOWER(COALESCE(company, '')) = ?;",
                            (c_low,),
                        ).fetchall()
                    }
                    filtered = []
                    for r in rows:
                        d = dict(r)
                        eid = d.get("entity_id") or ""
                        etype = d.get("entity_type") or ""
                        if (
                            d.get("workflow_run_id") in wf_ids
                            or eid in doc_ids
                            or eid in q_ids
                            or eid in calc_ids
                            or (etype == "workspace" and eid.lower() == c_low)
                        ):
                            filtered.append(d)
                    return filtered[:limit]
        return [dict(r) for r in rows]

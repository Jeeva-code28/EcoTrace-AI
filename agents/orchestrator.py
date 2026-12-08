"""Agent 1: Orchestrator Agent — DAG scheduler, checkpoint manager, retry & recovery controller."""

from __future__ import annotations

import json
import time
from typing import Any

from pydantic import BaseModel, Field

from agents.base import AgentContext, AgentResult, AgentStatus, BaseAgent, utc_now_iso
from agents.registry import AgentRegistry
from database import new_id
from database.models import AgentRunRecord, AuditEventRecord, WorkflowRunRecord


class OrchestratorInput(BaseModel):
    objective: str
    questionnaire_id: str | None = None
    max_questions: int | None = None
    max_retries_per_agent: int = 1
    resume_from_checkpoint: bool = False


class OrchestratorOutput(BaseModel):
    workflow_run_id: str
    final_status: str
    executed_agents: list[str] = Field(default_factory=list)
    failed_agents: list[str] = Field(default_factory=list)
    resumed_from_agent: str | None = None
    summary: str


class OrchestratorAgent(BaseAgent):
    agent_id = "orchestrator"
    name = "Orchestrator Agent"
    description = "Controls the 12-agent workflow, manages dependencies, checkpoints, retries, and recovery."
    dependencies = ()
    input_schema = OrchestratorInput
    output_schema = OrchestratorOutput

    def __init__(self, registry: AgentRegistry) -> None:
        self.registry = registry

    def run(self, payload: OrchestratorInput, ctx: AgentContext) -> tuple[OrchestratorOutput, list[str], int | None]:
        """Run or resume the dependency-ordered multi-agent workflow with checkpointing."""
        self.registry.sync_to_db(ctx.repo)
        started_at = utc_now_iso()
        t0 = time.perf_counter()

        completed_agents: set[str] = set()
        resumed_from: str | None = None

        if payload.resume_from_checkpoint:
            with ctx.db.transaction() as conn:
                wf_row = conn.execute(
                    "SELECT * FROM workflow_runs WHERE workflow_run_id = ?;",
                    (ctx.workflow_run_id,),
                ).fetchone()
            if wf_row:
                cp = json.loads(wf_row["checkpoint_json"] or "{}")
                completed_agents = set(cp.get("completed_agents", []))
                resumed_from = wf_row["last_completed_agent"]
                ctx.artifacts.update(cp.get("artifacts", {}))
                self._update_workflow_row(
                    ctx,
                    status=AgentStatus.RUNNING.value,
                    last_completed=resumed_from,
                    checkpoint={"completed_agents": sorted(completed_agents), "artifacts": ctx.artifacts},
                    error_message=None,
                )
        else:
            ctx.repo.create_workflow_run(
                WorkflowRunRecord(
                    workflow_run_id=ctx.workflow_run_id,
                    objective=payload.objective,
                    company=ctx.company,
                    reporting_period=ctx.reporting_period or ctx.reporting_year,
                    status=AgentStatus.RUNNING.value,
                    checkpoint={"completed_agents": [], "artifacts": {}},
                )
            )
            ctx.repo.log_audit_event(
                AuditEventRecord(
                    event_id=new_id("evt"),
                    workflow_run_id=ctx.workflow_run_id,
                    event_type="WORKFLOW_STARTED",
                    actor="orchestrator",
                    entity_type="workflow_run",
                    entity_id=ctx.workflow_run_id,
                    summary=f"Started workflow '{payload.objective[:100]}'.",
                )
            )

        # Determine worker execution order (excluding orchestrator itself)
        worker_order = [aid for aid in self.registry.execution_order() if aid != self.agent_id]
        executed: list[str] = []
        failed: list[str] = []
        logs: list[str] = []

        for aid in worker_order:
            if aid in completed_agents:
                logs.append(f"Checkpoint skip: '{aid}' already completed.")
                continue

            agent = self.registry.get(aid)
            raw_in = self._build_agent_input(aid, payload, ctx)
            result = self._execute_with_retry(agent, raw_in, ctx, max_retries=payload.max_retries_per_agent)

            if result.status in {AgentStatus.COMPLETED, AgentStatus.SKIPPED}:
                completed_agents.add(aid)
                executed.append(aid)
                ctx.artifacts[f"{aid}_output"] = result.output_data
                self._update_workflow_row(
                    ctx,
                    status=AgentStatus.RUNNING.value,
                    last_completed=aid,
                    checkpoint={"completed_agents": sorted(completed_agents), "artifacts": ctx.artifacts},
                    error_message=None,
                )
                ctx.repo.log_audit_event(
                    AuditEventRecord(
                        event_id=new_id("evt"),
                        workflow_run_id=ctx.workflow_run_id,
                        event_type="CHECKPOINT_SAVED",
                        actor="orchestrator",
                        entity_type="agent",
                        entity_id=aid,
                        summary=f"Checkpoint saved after '{aid}' ({result.status.value}).",
                    )
                )
            else:
                failed.append(aid)
                self._update_workflow_row(
                    ctx,
                    status=AgentStatus.FAILED.value,
                    last_completed=max(completed_agents) if completed_agents else None,
                    checkpoint={"completed_agents": sorted(completed_agents), "artifacts": ctx.artifacts},
                    error_message=result.error_message,
                )
                ctx.repo.log_audit_event(
                    AuditEventRecord(
                        event_id=new_id("evt"),
                        workflow_run_id=ctx.workflow_run_id,
                        event_type="WORKFLOW_FAILED",
                        actor="orchestrator",
                        entity_type="agent",
                        entity_id=aid,
                        summary=f"Workflow halted at '{aid}': {result.error_message}",
                    )
                )
                break

        final_status = AgentStatus.FAILED.value if failed else AgentStatus.COMPLETED.value
        completed_at = utc_now_iso()
        with ctx.db.transaction() as conn:
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = ?,
                    completed_at = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE workflow_run_id = ?;
                """,
                (final_status, completed_at, ctx.workflow_run_id),
            )

        summary = (
            f"Workflow {ctx.workflow_run_id} {final_status}: "
            f"{len(executed)} agent(s) executed, {len(failed)} failed."
        )
        out = OrchestratorOutput(
            workflow_run_id=ctx.workflow_run_id,
            final_status=final_status,
            executed_agents=executed,
            failed_agents=failed,
            resumed_from_agent=resumed_from,
            summary=summary,
        )
        # Also record Orchestrator's own AgentRunRecord
        orch_elapsed = round((time.perf_counter() - t0) * 1000, 2)
        ctx.repo.insert_agent_run(
            AgentRunRecord(
                execution_id=new_id("run"),
                workflow_run_id=ctx.workflow_run_id,
                agent_id=self.agent_id,
                status=final_status,
                input_summary=payload.model_dump_json()[:300],
                output_reference=summary,
                logs=logs + [summary],
                error_message=f"Failed at {failed}" if failed else None,
                started_at=started_at,
                ended_at=completed_at,
                duration_ms=orch_elapsed,
            )
        )
        return out, logs + [summary], None

    def _execute_with_retry(
        self,
        agent: BaseAgent,
        raw_in: dict[str, Any],
        ctx: AgentContext,
        *,
        max_retries: int,
    ) -> AgentResult:
        attempt = 0
        while True:
            res = agent.execute(raw_in, ctx, retry_count=attempt)
            ctx.repo.insert_agent_run(
                AgentRunRecord(
                    execution_id=res.execution_id,
                    workflow_run_id=ctx.workflow_run_id,
                    agent_id=res.agent_id,
                    status=res.status.value,
                    input_summary=res.input_summary,
                    output_reference=res.output_reference,
                    logs=res.logs,
                    error_message=res.error_message,
                    retry_count=res.retry_count,
                    token_usage=res.token_usage,
                    estimated_cost_usd=res.estimated_cost_usd,
                    started_at=res.started_at,
                    ended_at=res.ended_at,
                    duration_ms=res.duration_ms,
                )
            )
            if res.status != AgentStatus.FAILED:
                return res
            is_transient = bool(res.error_message and ("FAULT_INJECTION" in res.error_message or "Transient" in res.error_message))
            if not is_transient or attempt >= max_retries:
                return res
            attempt += 1
            ctx.repo.log_audit_event(
                AuditEventRecord(
                    event_id=new_id("evt"),
                    workflow_run_id=ctx.workflow_run_id,
                    event_type="AGENT_RETRYING",
                    actor="orchestrator",
                    entity_type="agent",
                    entity_id=agent.agent_id,
                    summary=f"Retrying '{agent.agent_id}' (attempt {attempt}) after transient failure.",
                )
            )

    @staticmethod
    def _build_agent_input(aid: str, payload: OrchestratorInput, ctx: AgentContext) -> dict[str, Any]:
        if aid == "planner":
            return {
                "objective": payload.objective,
                "has_documents": bool(ctx.document_paths),
                "has_questionnaire": bool(payload.questionnaire_id or ctx.questionnaire_id),
                "enable_web_search": ctx.settings.enable_web_search,
            }
        if aid == "research":
            return {
                "company": ctx.company,
                "reporting_year": ctx.reporting_year,
                "questionnaire_id": payload.questionnaire_id or ctx.questionnaire_id,
            }
        if aid == "web_search":
            return {"queries": list(ctx.web_queries)}
        if aid == "web_scraping":
            urls = list(ctx.web_urls) or list(ctx.artifacts.get("web_search_urls", []))
            return {"urls": urls}
        if aid == "document_extraction":
            return {"file_paths": [str(p) for p in ctx.document_paths]}
        if aid in {"esg_mapping", "verification", "report_generation"}:
            return {"questionnaire_id": payload.questionnaire_id or ctx.questionnaire_id}
        if aid == "rag":
            return {
                "questionnaire_id": payload.questionnaire_id or ctx.questionnaire_id,
                "max_questions": payload.max_questions,
            }
        if aid == "compliance":
            return {"framework": "BRSR"}
        return {}

    @staticmethod
    def _update_workflow_row(
        ctx: AgentContext,
        *,
        status: str,
        last_completed: str | None,
        checkpoint: dict[str, Any],
        error_message: str | None,
    ) -> None:
        with ctx.db.transaction() as conn:
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = ?,
                    last_completed_agent = ?,
                    checkpoint_json = ?,
                    error_message = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE workflow_run_id = ?;
                """,
                (status, last_completed, json.dumps(checkpoint, default=str), error_message, ctx.workflow_run_id),
            )

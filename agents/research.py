"""Agent 3: Research Agent — identifies required ESG disclosures and evidence gaps."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent


class ResearchInput(BaseModel):
    company: str | None = None
    reporting_year: str | None = None
    questionnaire_id: str | None = None


class ResearchOutput(BaseModel):
    required_metrics: list[str] = Field(default_factory=list)
    missing_metrics: list[str] = Field(default_factory=list)
    suggested_queries: list[str] = Field(default_factory=list)
    summary: str


class ResearchAgent(BaseAgent):
    agent_id = "research"
    name = "Research Agent"
    description = "Identifies which company ESG metrics and evidence records are required or missing."
    dependencies = ("planner",)
    input_schema = ResearchInput
    output_schema = ResearchOutput

    def run(self, payload: ResearchInput, ctx: AgentContext) -> tuple[ResearchOutput, list[str], int | None]:
        required = [
            "Scope 1 GHG emissions",
            "Scope 2 GHG emissions",
            "Electricity consumption",
            "Water withdrawal",
            "Waste generated",
            "Workforce diversity",
            "Occupational health & safety",
            "Board governance & oversight",
        ]
        if payload.questionnaire_id:
            q_rows = ctx.repo.list_questions(payload.questionnaire_id)
            q_metrics = {str(q["metric_name"]) for q in q_rows if q.get("metric_name")}
            if q_metrics:
                required = sorted(q_metrics)[:25]

        ev_rows = ctx.repo.list_evidence(limit=5000)
        present = {str(e.get("metric_name") or "").lower() for e in ev_rows}
        missing = [m for m in required if m.lower() not in present]

        queries: list[str] = []
        if payload.company and missing and ctx.settings.enable_web_search:
            queries.append(f"{payload.company} BRSR sustainability report {payload.reporting_year or ''}".strip())

        logs = [f"Evaluated {len(required)} required metrics; {len(missing)} currently lack indexed evidence."]
        out = ResearchOutput(
            required_metrics=required,
            missing_metrics=missing,
            suggested_queries=queries,
            summary=f"Identified {len(missing)} missing ESG metric(s) out of {len(required)}.",
        )
        ctx.artifacts["research"] = out.model_dump()
        return out, logs, None

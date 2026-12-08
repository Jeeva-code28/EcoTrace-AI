"""Agent 2: Planner Agent — translates ESG objective into an ordered dependency-aware task plan."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent


class PlannerInput(BaseModel):
    objective: str
    has_documents: bool = False
    has_questionnaire: bool = False
    enable_web_search: bool = False


class PlannerOutput(BaseModel):
    task_sequence: list[str]
    skipped_agents: list[str] = Field(default_factory=list)
    summary: str


class PlannerAgent(BaseAgent):
    agent_id = "planner"
    name = "Planner Agent"
    description = "Converts the ESG objective into ordered executable tasks and dependency stages."
    dependencies = ("orchestrator",)
    input_schema = PlannerInput
    output_schema = PlannerOutput

    def run(self, payload: PlannerInput, ctx: AgentContext) -> tuple[PlannerOutput, list[str], int | None]:
        sequence = [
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
        ]
        skipped: list[str] = []
        if not payload.enable_web_search and not ctx.web_queries:
            skipped.append("web_search")
        if not ctx.web_urls and not payload.enable_web_search:
            skipped.append("web_scraping")

        logs = [
            f"Planned {len(sequence)} workflow steps for objective: {payload.objective[:100]}",
            f"Optional steps likely skipped: {skipped or 'none'}",
        ]
        out = PlannerOutput(
            task_sequence=sequence,
            skipped_agents=skipped,
            summary=f"Planned {len(sequence)} steps ({len(skipped)} optional).",
        )
        ctx.artifacts["plan"] = out.model_dump()
        return out, logs, None

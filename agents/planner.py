"""Agent 2: Planner Agent — converts ESG objective into an ordered dependency-aware task plan."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from agents.base import AgentContext, BaseAgent


class PlannerInput(BaseModel):
    objective: str
    has_documents: bool = False
    has_questionnaire: bool = False
    enable_web_search: bool = False

    @field_validator("objective")
    @classmethod
    def _non_empty_objective(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("Objective must be a non-empty string.")
        return cleaned


class PlannerOutput(BaseModel):
    task_sequence: list[str]
    skipped_agents: list[str] = Field(default_factory=list)
    target_categories: list[str] = Field(default_factory=list)
    available_documents: list[str] = Field(default_factory=list)
    missing_data_hints: list[str] = Field(default_factory=list)
    summary: str


def _infer_categories(objective: str) -> list[str]:
    low = objective.lower()
    cats: list[str] = []
    if any(k in low for k in ("emission", "scope", "energy", "electricity", "water", "waste", "climate", "ghg", "environment")):
        cats.append("Environmental")
    if any(k in low for k in ("workforce", "employee", "diversity", "safety", "ltifr", "training", "social")):
        cats.append("Social")
    if any(k in low for k in ("board", "governance", "ethics", "audit", "compliance", "brsr", "policy")):
        cats.append("Governance")
    return cats or ["Environmental", "Social", "Governance"]


class PlannerAgent(BaseAgent):
    agent_id = "planner"
    name = "Planner Agent"
    description = "Converts the ESG objective into ordered executable tasks and dependency stages."
    dependencies = ("orchestrator",)
    input_schema = PlannerInput
    output_schema = PlannerOutput

    def run(self, payload: PlannerInput, ctx: AgentContext) -> tuple[PlannerOutput, list[str], int | None]:
        docs = ctx.repo.list_documents(company=ctx.company)
        available_docs = [d["original_filename"] for d in docs]
        has_qnr = bool(payload.has_questionnaire or ctx.questionnaire_id)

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
        if not has_qnr:
            skipped.extend(["esg_mapping", "rag"])

        missing_hints: list[str] = []
        if not available_docs and not payload.has_documents and not ctx.document_paths:
            missing_hints.append("No sustainability documents indexed or queued.")
        if not has_qnr:
            missing_hints.append("No questionnaire selected; mapping/RAG skipped.")

        categories = _infer_categories(payload.objective)
        logs = [
            f"Target ESG categories: {', '.join(categories)}",
            f"Indexed documents available: {len(available_docs)}; Questionnaire attached: {has_qnr}",
            f"Planned {len(sequence)} steps; skipped optional steps: {skipped or 'none'}",
        ]
        out = PlannerOutput(
            task_sequence=sequence,
            skipped_agents=skipped,
            target_categories=categories,
            available_documents=available_docs,
            missing_data_hints=missing_hints,
            summary=f"Planned {len(sequence)} steps for {', '.join(categories)} ({len(skipped)} skipped).",
        )
        ctx.artifacts["plan"] = out.model_dump()
        return out, logs, None

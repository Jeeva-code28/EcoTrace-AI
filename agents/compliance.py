"""Agent 10: Compliance Agent — evaluates configured ESG disclosure rules (BRSR)."""

from __future__ import annotations

from collections import Counter
from pydantic import BaseModel

from agents.base import AgentContext, BaseAgent
from compliance import ApplicabilityContext, ComplianceEngine


class ComplianceInput(BaseModel):
    framework: str = "BRSR"
    has_industrial_or_water_facilities: bool = True
    scope3_material_or_leadership: bool = True


class ComplianceOutput(BaseModel):
    framework: str
    rules_evaluated: int
    classification_counts: dict[str, int]
    summary: str


class ComplianceAgent(BaseAgent):
    agent_id = "compliance"
    name = "Compliance Agent"
    description = "Evaluates applicable ESG framework rules (BRSR) against verified evidence."
    dependencies = ("rag",)
    input_schema = ComplianceInput
    output_schema = ComplianceOutput

    def run(self, payload: ComplianceInput, ctx: AgentContext) -> tuple[ComplianceOutput, list[str], int | None]:
        engine = ComplianceEngine(ctx.db, ctx.repo)
        results = engine.evaluate_framework(
            payload.framework,
            context=ApplicabilityContext(
                company=ctx.company,
                reporting_year=ctx.reporting_year,
                has_industrial_or_water_facilities=payload.has_industrial_or_water_facilities,
                scope3_material_or_leadership=payload.scope3_material_or_leadership,
            ),
            workflow_run_id=ctx.workflow_run_id,
        )
        counts = dict(Counter(r.classification for r in results))
        summary = f"Evaluated {len(results)} {payload.framework} rule(s): {counts}"
        return (
            ComplianceOutput(
                framework=payload.framework,
                rules_evaluated=len(results),
                classification_counts=counts,
                summary=summary,
            ),
            [summary],
            None,
        )

"""Agent 9: Calculation Agent — executes deterministic Python Decimal GHG calculations."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent
from services.calculation_service import CalculationService


class CalculationActivityItem(BaseModel):
    scope: str
    activity_name: str
    activity_value: str
    activity_unit: str
    factor_code: str | None = None
    methodology: str = "activity-based"
    organisational_boundary: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class CalculationInput(BaseModel):
    activities: list[CalculationActivityItem] = Field(default_factory=list)


class CalculationOutput(BaseModel):
    calculations_executed: int
    calculated_count: int
    insufficient_factor_count: int
    summary: str


class CalculationAgent(BaseAgent):
    agent_id = "calculation"
    name = "Calculation Agent"
    description = "Executes deterministic Decimal emissions calculations with sourced factors."
    dependencies = ("rag",)
    input_schema = CalculationInput
    output_schema = CalculationOutput

    def run(self, payload: CalculationInput, ctx: AgentContext) -> tuple[CalculationOutput, list[str], int | None]:
        calc_svc = CalculationService(ctx.db, ctx.repo)
        activities = list(payload.activities)

        # Auto-discover calculable numeric electricity/fuel evidence if none explicitly passed
        if not activities:
            for ev in ctx.repo.list_evidence(limit=500):
                if ev.get("is_duplicate"):
                    continue
                val_num = ev.get("value_numeric")
                unit = (ev.get("unit") or "").lower()
                metric = (ev.get("metric_name") or "").lower()
                if not val_num or not unit:
                    continue
                if "electricity" in metric and unit in {"kwh", "mwh", "gwh", "gj"}:
                    activities.append(
                        CalculationActivityItem(
                            scope="Scope 2",
                            activity_name="Grid Electricity",
                            activity_value=str(val_num),
                            activity_unit=str(ev["unit"]),
                            factor_code="IN_GRID_CEA_V20",
                            methodology="location-based",
                            organisational_boundary=ev.get("organisational_boundary"),
                            evidence_ids=[ev["evidence_id"]],
                        )
                    )
                elif "diesel" in (ev.get("source_text") or "").lower() and unit in {"l", "litre", "litres", "kl"}:
                    activities.append(
                        CalculationActivityItem(
                            scope="Scope 1",
                            activity_name="Diesel",
                            activity_value=str(val_num),
                            activity_unit=str(ev["unit"]),
                            factor_code="UK_DESNZ_2024_DIESEL",
                            methodology="stationary-or-mobile-combustion",
                            organisational_boundary=ev.get("organisational_boundary"),
                            evidence_ids=[ev["evidence_id"]],
                        )
                    )
                if len(activities) >= 20:
                    break

        calculated = 0
        insufficient = 0
        logs: list[str] = []
        for item in activities:
            rec = calc_svc.run_calculation(
                scope=item.scope,
                activity_name=item.activity_name,
                activity_value=item.activity_value,
                activity_unit=item.activity_unit,
                factor_code=item.factor_code,
                methodology=item.methodology,
                company=ctx.company,
                organisational_boundary=item.organisational_boundary,
                reporting_year=ctx.reporting_year,
                evidence_ids=item.evidence_ids,
                workflow_run_id=ctx.workflow_run_id,
            )
            if rec.status == "CALCULATED":
                calculated += 1
            else:
                insufficient += 1
            logs.append(f"{rec.scope} ({rec.activity_name}): {rec.status} -> {rec.output_tco2e or 'N/A'} tCO2e")

        return (
            CalculationOutput(
                calculations_executed=len(activities),
                calculated_count=calculated,
                insufficient_factor_count=insufficient,
                summary=f"Executed {len(activities)} calculation(s): {calculated} computed, {insufficient} missing factor.",
            ),
            logs or ["No new calculable activity inputs discovered in current run."],
            None,
        )

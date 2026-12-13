"""Agent 9: Calculation Agent — executes deterministic Python Decimal GHG calculations."""

from __future__ import annotations

from decimal import Decimal
from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent
from core.exceptions import CalculationError


class CalculationActivityItem(BaseModel):
    scope: str
    activity_name: str
    activity_value: str
    activity_unit: str
    factor_code: str | None = None
    methodology: str = "activity-based"
    organisational_boundary: str | None = None
    contractual_instrument: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class CalculationInput(BaseModel):
    activities: list[CalculationActivityItem] = Field(default_factory=list)


class CalculationOutput(BaseModel):
    calculations_executed: int
    calculated_count: int
    insufficient_factor_count: int
    error_count: int = 0
    total_tco2e: str = "0.0000"
    calculation_ids: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    summary: str


class CalculationAgent(BaseAgent):
    agent_id = "calculation"
    name = "Calculation Agent"
    description = "Executes deterministic Decimal emissions calculations with sourced factors."
    dependencies = ("rag",)
    input_schema = CalculationInput
    output_schema = CalculationOutput

    def run(self, payload: CalculationInput, ctx: AgentContext) -> tuple[CalculationOutput, list[str], int | None]:
        from services.calculation_service import CalculationService

        calc_svc = CalculationService(ctx.db, ctx.repo)
        activities = list(payload.activities)

        if not activities:
            period_target = (ctx.reporting_period or ctx.reporting_year or "").strip().lower()
            for ev in ctx.repo.list_evidence(limit=500, company=ctx.company):
                if ev.get("is_duplicate"):
                    continue
                if period_target:
                    ev_periods = {
                        str(ev.get("reporting_year") or "").strip().lower(),
                        str(ev.get("reporting_period") or "").strip().lower(),
                    }
                    if period_target not in ev_periods:
                        continue

                val_num = ev.get("value_numeric")
                unit = (ev.get("unit") or "").lower()
                metric = (ev.get("metric_name") or "").lower()
                src_low = (ev.get("source_text") or "").lower()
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
                elif "diesel" in src_low and unit in {"l", "litre", "litres", "kl"}:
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
                elif "natural gas" in src_low and unit in {"kwh", "mwh", "gj"}:
                    activities.append(
                        CalculationActivityItem(
                            scope="Scope 1",
                            activity_name="Natural Gas",
                            activity_value=str(val_num),
                            activity_unit=str(ev["unit"]),
                            factor_code="UK_DESNZ_2024_NATGAS",
                            methodology="stationary-combustion",
                            organisational_boundary=ev.get("organisational_boundary"),
                            evidence_ids=[ev["evidence_id"]],
                        )
                    )
                elif ("rail" in src_low or "business travel" in src_low) and unit in {"pkm", "passenger-km", "passengerkm"}:
                    activities.append(
                        CalculationActivityItem(
                            scope="Scope 3",
                            activity_name="National Rail Travel",
                            activity_value=str(val_num),
                            activity_unit=str(ev["unit"]),
                            factor_code="UK_DESNZ_2024_RAIL",
                            methodology="distance-based",
                            organisational_boundary=ev.get("organisational_boundary"),
                            evidence_ids=[ev["evidence_id"]],
                        )
                    )
                if len(activities) >= 20:
                    break

        calculated = 0
        insufficient = 0
        err_count = 0
        total_tco2e = Decimal("0")
        calc_ids: list[str] = []
        errors: list[str] = []
        logs: list[str] = []

        for item in activities:
            try:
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
                    contractual_instrument=item.contractual_instrument,
                    evidence_ids=item.evidence_ids,
                    workflow_run_id=ctx.workflow_run_id,
                )
                calc_ids.append(rec.calculation_id)
                if rec.status == "CALCULATED" and rec.output_tco2e is not None:
                    calculated += 1
                    total_tco2e += Decimal(str(rec.output_tco2e))
                else:
                    insufficient += 1
                logs.append(f"{rec.scope} ({rec.activity_name}): {rec.status} -> {rec.output_tco2e or 'N/A'} tCO2e")
            except CalculationError as exc:
                err_count += 1
                msg = f"{item.scope} ({item.activity_name}): {exc}"
                errors.append(msg)
                logs.append(f"Calculation rejected: {msg}")

        return (
            CalculationOutput(
                calculations_executed=len(activities),
                calculated_count=calculated,
                insufficient_factor_count=insufficient,
                error_count=err_count,
                total_tco2e=f"{total_tco2e:.4f}",
                calculation_ids=calc_ids,
                errors=errors,
                summary=(
                    f"Executed {len(activities)} calculation(s): {calculated} computed ({total_tco2e:.4f} tCO2e), "
                    f"{insufficient} missing factor, {err_count} rejected."
                ),
            ),
            logs or ["No new calculable activity inputs discovered in current run."],
            None,
        )

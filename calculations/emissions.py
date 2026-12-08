"""Deterministic Python Decimal GHG emissions calculation engine."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from core.exceptions import CalculationError
from database import new_id
from database.models import CalculationRecord
from calculations.factor_repository import FactorRepository
from calculations.unit_conversion import convert_decimal


def _quantize(val: Decimal, places: str = "0.0001") -> Decimal:
    return val.quantize(Decimal(places), rounding=ROUND_HALF_UP)


class EmissionsCalculator:
    """Executes deterministic Scope 1, 2, and 3 calculations with full lineage."""

    def __init__(self, factor_repo: FactorRepository) -> None:
        self.factor_repo = factor_repo

    def calculate(
        self,
        *,
        scope: str,
        activity_name: str,
        activity_value: Decimal | str | int | float,
        activity_unit: str,
        factor_code: str | None = None,
        methodology: str = "activity-based",
        company: str | None = None,
        facility: str | None = None,
        organisational_boundary: str | None = None,
        reporting_year: str | None = None,
        region: str | None = None,
        contractual_instrument: str | None = None,
        evidence_ids: list[str] | None = None,
        workflow_run_id: str | None = None,
    ) -> CalculationRecord:
        """Compute EMISSIONS = ACTIVITY DATA * EMISSION FACTOR using Decimal precision."""
        try:
            dec_activity = Decimal(str(activity_value).replace(",", "").strip())
        except Exception as exc:
            raise CalculationError(f"Invalid numeric activity value: {activity_value!r}") from exc

        if dec_activity < 0:
            raise CalculationError("Activity data cannot be negative.")

        if scope.lower() == "scope 2" and methodology.lower() == "market-based" and not contractual_instrument:
            return CalculationRecord(
                calculation_id=new_id("calc"),
                workflow_run_id=workflow_run_id,
                factor_id=None,
                scope=scope,
                methodology=methodology,
                company=company,
                facility=facility,
                organisational_boundary=organisational_boundary,
                reporting_year=reporting_year,
                activity_name=activity_name,
                activity_value=str(dec_activity),
                original_unit=activity_unit,
                converted_value=str(dec_activity),
                converted_unit=activity_unit,
                formula="MISSING_CONTRACTUAL_DATA_FOR_MARKET_BASED_SCOPE_2",
                output_tco2e=None,
                status="INSUFFICIENT_FACTOR_DATA",
                evidence_ids=evidence_ids or [],
            )

        factor = (
            self.factor_repo.get_by_code(factor_code)
            if factor_code
            else self.factor_repo.find_factor(
                scope=scope,
                activity_keyword=activity_name,
                region=region,
                valid_year=reporting_year,
            )
        )
        if not factor:
            return CalculationRecord(
                calculation_id=new_id("calc"),
                workflow_run_id=workflow_run_id,
                factor_id=None,
                scope=scope,
                methodology=methodology,
                company=company,
                facility=facility,
                organisational_boundary=organisational_boundary,
                reporting_year=reporting_year,
                activity_name=activity_name,
                activity_value=str(dec_activity),
                original_unit=activity_unit,
                converted_value=str(dec_activity),
                converted_unit=activity_unit,
                formula="INSUFFICIENT_FACTOR_DATA (no verified emission factor found)",
                output_tco2e=None,
                status="INSUFFICIENT_FACTOR_DATA",
                evidence_ids=evidence_ids or [],
            )

        target_unit = str(factor["activity_unit"])
        converted = convert_decimal(dec_activity, activity_unit, target_unit)
        dec_factor = Decimal(str(factor["factor_value"]))
        emissions_tco2e = _quantize(converted * dec_factor, "0.0001")
        formula = (
            f"{_quantize(converted, '0.0001')} {target_unit} * "
            f"{dec_factor} {factor['factor_unit']} = {emissions_tco2e} tCO2e"
        )

        return CalculationRecord(
            calculation_id=new_id("calc"),
            workflow_run_id=workflow_run_id,
            factor_id=factor["factor_id"],
            scope=scope,
            methodology=methodology,
            company=company,
            facility=facility,
            organisational_boundary=organisational_boundary,
            reporting_year=reporting_year,
            activity_name=activity_name,
            activity_value=str(dec_activity),
            original_unit=activity_unit,
            converted_value=str(_quantize(converted, "0.0001")),
            converted_unit=target_unit,
            emission_factor_value=str(dec_factor),
            factor_source=f"{factor['source_name']} ({factor['source_url']})",
            factor_version=factor["version"],
            formula=formula,
            output_tco2e=str(emissions_tco2e),
            status="CALCULATED",
            evidence_ids=evidence_ids or [],
        )

    @staticmethod
    def aggregate_emissions(
        records: list[CalculationRecord | dict[str, Any]],
        *,
        allow_mixed_boundaries: bool = False,
    ) -> Decimal:
        """Sum calculated tCO2e values while guarding against mismatched organisational boundaries."""
        boundaries: set[str] = set()
        years: set[str] = set()
        total = Decimal("0")

        for rec in records:
            status = rec.status if isinstance(rec, CalculationRecord) else rec.get("status")
            out_val = rec.output_tco2e if isinstance(rec, CalculationRecord) else rec.get("output_tco2e")
            if status != "CALCULATED" or out_val is None:
                continue
            b = rec.organisational_boundary if isinstance(rec, CalculationRecord) else rec.get("organisational_boundary")
            y = rec.reporting_year if isinstance(rec, CalculationRecord) else rec.get("reporting_year")
            if b:
                boundaries.add(str(b).strip())
            if y:
                years.add(str(y).strip())
            total += Decimal(str(out_val))

        if not allow_mixed_boundaries and len(boundaries) > 1:
            raise CalculationError(
                f"Cannot combine emissions across differing organisational boundaries without justification: {sorted(boundaries)}"
            )
        if len(years) > 1:
            raise CalculationError(
                f"Cannot combine emissions across differing reporting years: {sorted(years)}"
            )
        return _quantize(total, "0.0001")

    @staticmethod
    def calculate_intensity(emissions_tco2e: Decimal, denominator: Decimal) -> Decimal:
        """Compute deterministic ESG intensity KPI (e.g., tCO2e per FTE or unit revenue)."""
        if denominator <= 0:
            raise CalculationError("Intensity denominator must be positive.")
        return _quantize(emissions_tco2e / denominator, "0.0001")

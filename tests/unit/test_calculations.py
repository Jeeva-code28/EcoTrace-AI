"""Stage 5 tests for deterministic Decimal emissions calculations and unit conversion."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import pytest

from calculations import convert_decimal
from core.exceptions import CalculationError
from database import DatabaseManager, EcoTraceRepository
from services.calculation_service import CalculationService


def test_unit_conversions_and_incompatible_guard() -> None:
    assert convert_decimal(Decimal("2500"), "kWh", "MWh") == Decimal("2.5")
    assert convert_decimal(Decimal("3.6"), "GJ", "MWh") == Decimal("1")
    assert convert_decimal(Decimal("5"), "KL", "litres") == Decimal("5000")
    assert convert_decimal(Decimal("2500"), "mL", "litres") == Decimal("2.5")
    assert convert_decimal(Decimal("2"), "ML", "KL") == Decimal("2000")
    with pytest.raises(CalculationError):
        convert_decimal(Decimal("100"), "KL", "MWh")


def test_scope1_scope2_scope3_and_missing_factor(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "calc.db")
    db.apply_migrations()
    repo = EcoTraceRepository(db)
    svc = CalculationService(db, repo)

    # Scope 1 Diesel: 10,000 litres * 0.002510 tCO2e/litre = 25.1000 tCO2e
    s1 = svc.run_calculation(
        scope="Scope 1",
        activity_name="Diesel",
        activity_value="10",
        activity_unit="KL",  # tests automatic KL -> litre conversion!
        factor_code="UK_DESNZ_2024_DIESEL",
        organisational_boundary="Operational Control - Plant A",
        reporting_year="2024",
    )
    assert s1.status == "CALCULATED"
    assert Decimal(s1.output_tco2e) == Decimal("25.1000")

    # Scope 2 Location-Based (India CEA v20): 200,000 kWh (=200 MWh) * 0.727 = 145.4000 tCO2e
    s2 = svc.run_calculation(
        scope="Scope 2",
        methodology="location-based",
        activity_name="Grid Electricity",
        activity_value="200000",
        activity_unit="kWh",
        factor_code="IN_GRID_CEA_V20",
        organisational_boundary="Operational Control - Plant A",
        reporting_year="2024",
    )
    assert s2.status == "CALCULATED"
    assert Decimal(s2.output_tco2e) == Decimal("145.4000")

    # Scope 2 Market-Based without contractual instrument returns INSUFFICIENT_FACTOR_DATA
    s2_mkt_missing = svc.run_calculation(
        scope="Scope 2",
        methodology="market-based",
        activity_name="Grid Electricity",
        activity_value="100",
        activity_unit="MWh",
    )
    assert s2_mkt_missing.status == "INSUFFICIENT_FACTOR_DATA"
    assert s2_mkt_missing.output_tco2e is None

    # Scope 3 National Rail: 50,000 passenger-km * 0.00003546 = 1.7730 tCO2e
    s3 = svc.run_calculation(
        scope="Scope 3",
        activity_name="National Rail Travel",
        activity_value="50000",
        activity_unit="passenger-km",
        factor_code="UK_DESNZ_2024_RAIL",
        organisational_boundary="Operational Control - Plant A",
        reporting_year="2024",
    )
    assert s3.status == "CALCULATED"
    assert Decimal(s3.output_tco2e) == Decimal("1.7730")

    # Missing emission factor returns INSUFFICIENT_FACTOR_DATA
    missing = svc.run_calculation(
        scope="Scope 1",
        activity_name="Exotic Refrigerant XYZ-999",
        activity_value="50",
        activity_unit="kg",
    )
    assert missing.status == "INSUFFICIENT_FACTOR_DATA"
    assert missing.output_tco2e is None

    # Same boundary aggregation succeeds
    total = svc.calculator.aggregate_emissions([s1, s2, s3])
    assert total == Decimal("172.2730")

    # Differing boundary aggregation blocked
    s1_other = svc.run_calculation(
        scope="Scope 1",
        activity_name="Diesel",
        activity_value="1000",
        activity_unit="litres",
        factor_code="UK_DESNZ_2024_DIESEL",
        organisational_boundary="Equity Share - Subsidiary B",
        reporting_year="2024",
    )
    with pytest.raises(CalculationError):
        svc.calculator.aggregate_emissions([s1, s1_other])

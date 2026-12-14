"""Deterministic Decimal unit conversion utilities for ESG activity data."""

from __future__ import annotations

from decimal import Decimal

from core.exceptions import CalculationError

# Canonical base units per dimension:
# - energy -> MWh
# - volume -> litre
# - mass -> kg
# - emissions -> tCO2e
# - distance -> passenger-km

_UNIT_TABLE: dict[str, tuple[str, Decimal]] = {
    # Energy (base: MWh)
    "wh": ("energy", Decimal("0.000001")),
    "kwh": ("energy", Decimal("0.001")),
    "mwh": ("energy", Decimal("1")),
    "gwh": ("energy", Decimal("1000")),
    "mj": ("energy", Decimal("1") / Decimal("3600")),
    "gj": ("energy", Decimal("1") / Decimal("3.6")),
    "tj": ("energy", Decimal("1000") / Decimal("3.6")),
    # Volume (base: litre)
    "l": ("volume", Decimal("1")),
    "litre": ("volume", Decimal("1")),
    "litres": ("volume", Decimal("1")),
    "liter": ("volume", Decimal("1")),
    "liters": ("volume", Decimal("1")),
    "ml": ("volume", Decimal("0.001")),
    "millilitre": ("volume", Decimal("0.001")),
    "millilitres": ("volume", Decimal("0.001")),
    "milliliter": ("volume", Decimal("0.001")),
    "milliliters": ("volume", Decimal("0.001")),
    "kl": ("volume", Decimal("1000")),
    "m3": ("volume", Decimal("1000")),
    "megalitre": ("volume", Decimal("1000000")),
    "megalitres": ("volume", Decimal("1000000")),
    "megaliter": ("volume", Decimal("1000000")),
    "megaliters": ("volume", Decimal("1000000")),
    # Mass (base: kg)
    "g": ("mass", Decimal("0.001")),
    "kg": ("mass", Decimal("1")),
    "mt": ("mass", Decimal("1000")),
    "t": ("mass", Decimal("1000")),
    "tonne": ("mass", Decimal("1000")),
    "tonnes": ("mass", Decimal("1000")),
    # Emissions (base: tCO2e)
    "kgco2e": ("emissions", Decimal("0.001")),
    "tco2e": ("emissions", Decimal("1")),
    "mtco2e": ("emissions", Decimal("1000000")),
    # Distance (base: passenger-km)
    "pkm": ("distance", Decimal("1")),
    "passenger-km": ("distance", Decimal("1")),
    "passengerkm": ("distance", Decimal("1")),
}


def normalize_unit_name(unit: str) -> str:
    cleaned = (unit or "").strip().replace(" ", "")
    # Preserve SI prefix distinction between Megalitre ("ML") and millilitre ("mL"/"ml")
    if cleaned == "ML":
        return "megalitre"
    return cleaned.lower()


def convert_decimal(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    """Convert a Decimal quantity between compatible ESG units without floating-point drift."""
    u_from = normalize_unit_name(from_unit)
    u_to = normalize_unit_name(to_unit)
    if u_from == u_to:
        return value
    if u_from not in _UNIT_TABLE:
        raise CalculationError(f"Unsupported source unit '{from_unit}'.")
    if u_to not in _UNIT_TABLE:
        raise CalculationError(f"Unsupported target unit '{to_unit}'.")

    dim_from, scale_from = _UNIT_TABLE[u_from]
    dim_to, scale_to = _UNIT_TABLE[u_to]
    if dim_from != dim_to:
        raise CalculationError(
            f"Incompatible unit conversion from '{from_unit}' ({dim_from}) to '{to_unit}' ({dim_to})."
        )
    base_val = value * scale_from
    return base_val / scale_to

"""Application service for deterministic emissions calculations and factor management."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from calculations import EmissionsCalculator, FactorRepository
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import AuditEventRecord, CalculationRecord


class CalculationService:
    """Coordinates factor seeding, deterministic Decimal emission runs, and SQLite audit persistence."""

    def __init__(self, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.db = db
        self.repo = repo
        self.factor_repo = FactorRepository(db, repo)
        self.calculator = EmissionsCalculator(self.factor_repo)
        self.factor_repo.seed_default_factors()

    def run_calculation(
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
        record = self.calculator.calculate(
            scope=scope,
            activity_name=activity_name,
            activity_value=activity_value,
            activity_unit=activity_unit,
            factor_code=factor_code,
            methodology=methodology,
            company=company,
            facility=facility,
            organisational_boundary=organisational_boundary,
            reporting_year=reporting_year,
            region=region,
            contractual_instrument=contractual_instrument,
            evidence_ids=evidence_ids,
            workflow_run_id=workflow_run_id,
        )
        self.repo.insert_calculation(record)
        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                workflow_run_id=workflow_run_id,
                event_type="EMISSIONS_CALCULATED" if record.status == "CALCULATED" else "CALCULATION_INCOMPLETE",
                actor="calculation_service",
                entity_type="calculation",
                entity_id=record.calculation_id,
                summary=f"{record.scope} | {record.activity_name}: {record.formula}",
                payload={"status": record.status, "factor_source": record.factor_source},
            )
        )
        return record

    def list_calculations(
        self,
        *,
        company: str | None = None,
        reporting_year: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if company:
            clauses.append("LOWER(COALESCE(company, '')) = LOWER(?)")
            params.append(company)
        if reporting_year:
            clauses.append("COALESCE(reporting_year, '') = ?")
            params.append(reporting_year)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM calculations {where} ORDER BY created_at DESC;",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def list_factors(self) -> list[dict[str, Any]]:
        return self.factor_repo.list_factors()

"""Agent 11: Verification Agent — checks citations, periods, units, boundaries, calculations, and conflicts."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent
from calculations import EmissionsCalculator, FactorRepository
from verification import VerificationService


class VerificationInput(BaseModel):
    questionnaire_id: str | None = None


class VerificationOutput(BaseModel):
    checked_answers: int
    citations_passed: int
    citations_failed: int
    conflicts_detected: int
    calculations_checked: int = 0
    calculations_reproducible: int = 0
    failed_details: list[dict] = Field(default_factory=list)
    summary: str


class VerificationAgent(BaseAgent):
    agent_id = "verification"
    name = "Verification Agent"
    description = "Validates answer citations, calculations, units, boundaries, and conflicting evidence."
    dependencies = ("calculation", "compliance")
    input_schema = VerificationInput
    output_schema = VerificationOutput

    def run(self, payload: VerificationInput, ctx: AgentContext) -> tuple[VerificationOutput, list[str], int | None]:
        ver = VerificationService(ctx.db, ctx.repo)
        qid = payload.questionnaire_id or ctx.questionnaire_id
        if qid:
            stats = ver.verify_questionnaire_answers(
                qid,
                workflow_run_id=ctx.workflow_run_id,
                company=ctx.company,
                reporting_period=ctx.reporting_period or ctx.reporting_year,
            )
        else:
            conflicts = ver.conflict_detector.detect_conflicts(
                workflow_run_id=ctx.workflow_run_id,
                company=ctx.company,
                reporting_year=ctx.reporting_period or ctx.reporting_year,
            )
            stats = {
                "checked_answers": 0,
                "citations_passed": 0,
                "citations_failed": 0,
                "conflicts_detected": len(conflicts),
                "failed_details": [],
            }

        # Verify reproducibility of calculations executed in this workflow (and scoped company runs)
        reproducible = 0
        with ctx.db.transaction() as conn:
            if ctx.company:
                calcs = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT * FROM calculations
                        WHERE status = 'CALCULATED'
                          AND (workflow_run_id = ? OR (workflow_run_id IS NULL AND LOWER(COALESCE(company, '')) = LOWER(?)));
                        """,
                        (ctx.workflow_run_id, ctx.company),
                    ).fetchall()
                ]
            else:
                calcs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM calculations WHERE workflow_run_id = ? AND status = 'CALCULATED';",
                        (ctx.workflow_run_id,),
                    ).fetchall()
                ]
        if calcs:
            factor_repo = FactorRepository(ctx.db, ctx.repo)
            calculator = EmissionsCalculator(factor_repo)
            factors_by_id = {f["factor_id"]: f for f in factor_repo.list_factors()}
            for c in calcs:
                f_row = factors_by_id.get(c.get("factor_id") or "")
                try:
                    recheck = calculator.calculate(
                        scope=c["scope"],
                        activity_name=c["activity_name"],
                        activity_value=c["activity_value"],
                        activity_unit=c["original_unit"],
                        factor_code=f_row["factor_code"] if f_row else None,
                        methodology=c["methodology"],
                        organisational_boundary=c.get("organisational_boundary"),
                        reporting_year=c.get("reporting_year"),
                        contractual_instrument="recheck" if c["methodology"] == "market-based" else None,
                    )
                    if recheck.output_tco2e == c.get("output_tco2e"):
                        reproducible += 1
                except Exception:
                    continue

        summary = (
            f"Verified {stats['checked_answers']} answer(s) "
            f"({stats['citations_passed']} pass, {stats['citations_failed']} fail); "
            f"{reproducible}/{len(calcs)} calculation(s) reproduced; "
            f"detected {stats['conflicts_detected']} new conflict(s)."
        )
        return (
            VerificationOutput(
                checked_answers=stats["checked_answers"],
                citations_passed=stats["citations_passed"],
                citations_failed=stats["citations_failed"],
                conflicts_detected=stats["conflicts_detected"],
                calculations_checked=len(calcs),
                calculations_reproducible=reproducible,
                failed_details=stats.get("failed_details", [])[:20],
                summary=summary,
            ),
            [summary],
            None,
        )

"""Deterministic ESG compliance evaluation engine with applicability and materiality checks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from compliance.rule_loader import ComplianceRuleLoader
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import AuditEventRecord, ComplianceResultRecord

COMPLIANCE_CLASSIFICATIONS: tuple[str, ...] = (
    "DISCLOSED",
    "MISSING_DISCLOSURE",
    "POTENTIAL_NON_COMPLIANCE",
    "NOT_APPLICABLE",
    "NEEDS_HUMAN_REVIEW",
)

_NON_COMPLIANCE_MARKERS = re.compile(
    r"\b(non-compliant|regulatory\s+penalty|fine\s+imposed|show[- ]cause|violation\s+of\s+environmental|not\s+disclosed\s+due\s+to\s+non-compliance)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ApplicabilityContext:
    """Organization applicability and materiality flags passed into compliance evaluation."""

    company: str | None = None
    reporting_year: str | None = None
    has_industrial_or_water_facilities: bool = True
    scope3_material_or_leadership: bool = True


class ComplianceEngine:
    """Evaluates configured framework rules against verified SQLite evidence and conflicts."""

    def __init__(self, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.db = db
        self.repo = repo
        self.loader = ComplianceRuleLoader(db, repo)

    def evaluate_framework(
        self,
        framework: str = "BRSR",
        *,
        context: ApplicabilityContext | None = None,
        workflow_run_id: str | None = None,
    ) -> list[ComplianceResultRecord]:
        ctx = context or ApplicabilityContext()
        self.loader.seed_framework_rules(framework)
        rules = self.loader.list_rules(framework)
        if not rules:
            return []

        all_evidence = self.repo.list_evidence(limit=5000)
        if ctx.company:
            all_evidence = [
                e for e in all_evidence
                if not e.get("company") or str(e["company"]).lower() == ctx.company.lower()
            ]
        if ctx.reporting_year:
            all_evidence = [
                e for e in all_evidence
                if not e.get("reporting_year") or str(e["reporting_year"]) == str(ctx.reporting_year)
            ]

        with self.db.transaction() as conn:
            open_conflicts = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT c.*
                    FROM conflicts c
                    LEFT JOIN evidence e ON e.evidence_id = c.evidence_a_id
                    WHERE c.status = 'OPEN'
                      AND (? IS NULL OR LOWER(COALESCE(e.company, '')) = LOWER(?));
                    """,
                    (ctx.company, ctx.company),
                ).fetchall()
            ]
        conflict_metrics = {str(c["metric_name"]).lower() for c in open_conflicts}

        results: list[ComplianceResultRecord] = []
        for rule in rules:
            res = self._evaluate_single_rule(
                rule=rule,
                evidence_rows=all_evidence,
                conflict_metrics=conflict_metrics,
                context=ctx,
                workflow_run_id=workflow_run_id,
            )
            self.repo.insert_compliance_result(res)
            results.append(res)

        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                workflow_run_id=workflow_run_id,
                event_type="COMPLIANCE_EVALUATED",
                actor="compliance_engine",
                entity_type="framework",
                entity_id=framework,
                summary=f"Evaluated {len(results)} rule(s) under {framework}.",
            )
        )
        return results

    def _evaluate_single_rule(
        self,
        *,
        rule: dict[str, Any],
        evidence_rows: list[dict[str, Any]],
        conflict_metrics: set[str],
        context: ApplicabilityContext,
        workflow_run_id: str | None,
    ) -> ComplianceResultRecord:
        condition = str(rule.get("applicability_condition") or "always")
        if condition == "has_industrial_or_water_facilities" and not context.has_industrial_or_water_facilities:
            return ComplianceResultRecord(
                result_id=new_id("cres"),
                workflow_run_id=workflow_run_id,
                rule_id=rule["rule_id"],
                company=context.company,
                reporting_year=context.reporting_year,
                classification="NOT_APPLICABLE",
                rationale="Applicability check: entity has no industrial/ZLD-regulated facilities.",
                evidence_ids=[],
            )
        if condition == "scope3_material_or_leadership" and not context.scope3_material_or_leadership:
            return ComplianceResultRecord(
                result_id=new_id("cres"),
                workflow_run_id=workflow_run_id,
                rule_id=rule["rule_id"],
                company=context.company,
                reporting_year=context.reporting_year,
                classification="NOT_APPLICABLE",
                rationale="Materiality check: Scope 3 leadership indicator marked non-material/not applicable.",
                evidence_ids=[],
            )

        required_metrics: list[str] = json.loads(rule.get("required_metrics_json") or "[]")
        matched_evidence: list[dict[str, Any]] = []
        matched_metrics: set[str] = set()

        for ev in evidence_rows:
            ev_metric = str(ev.get("metric_name") or "").lower()
            ev_text = str(ev.get("source_text") or "").lower()
            for req_m in required_metrics:
                req_l = req_m.lower()
                if req_l in ev_metric or ev_metric == req_l or req_l in ev_text:
                    matched_evidence.append(ev)
                    matched_metrics.add(req_m)

        ev_ids = list({e["evidence_id"] for e in matched_evidence})
        if not matched_evidence:
            # Missing local evidence is MISSING_DISCLOSURE, never unproven non-compliance
            return ComplianceResultRecord(
                result_id=new_id("cres"),
                workflow_run_id=workflow_run_id,
                rule_id=rule["rule_id"],
                company=context.company,
                reporting_year=context.reporting_year,
                classification="MISSING_DISCLOSURE",
                rationale=(
                    f"No supporting evidence indexed for required metric(s): {', '.join(required_metrics)}. "
                    "Absence of indexed disclosure does not prove regulatory non-compliance."
                ),
                evidence_ids=[],
            )

        # Check explicit regulatory violation / non-compliance statement in evidence
        for ev in matched_evidence:
            if _NON_COMPLIANCE_MARKERS.search(str(ev.get("source_text") or "")):
                return ComplianceResultRecord(
                    result_id=new_id("cres"),
                    workflow_run_id=workflow_run_id,
                    rule_id=rule["rule_id"],
                    company=context.company,
                    reporting_year=context.reporting_year,
                    classification="POTENTIAL_NON_COMPLIANCE",
                    rationale=f"Evidence [{ev['evidence_id']}] indicates potential regulatory breach or penalty.",
                    evidence_ids=ev_ids,
                )

        if any(m.lower() in conflict_metrics for m in required_metrics):
            return ComplianceResultRecord(
                result_id=new_id("cres"),
                workflow_run_id=workflow_run_id,
                rule_id=rule["rule_id"],
                company=context.company,
                reporting_year=context.reporting_year,
                classification="NEEDS_HUMAN_REVIEW",
                rationale="Open evidence conflict detected on required disclosure metric; human review required.",
                evidence_ids=ev_ids,
            )

        missing_subset = [m for m in required_metrics if m not in matched_metrics]
        if missing_subset or bool(rule.get("is_provisional")):
            reason = (
                f"Partial disclosure (missing {', '.join(missing_subset)})."
                if missing_subset
                else "Provisional framework mapping; requires analyst sign-off."
            )
            return ComplianceResultRecord(
                result_id=new_id("cres"),
                workflow_run_id=workflow_run_id,
                rule_id=rule["rule_id"],
                company=context.company,
                reporting_year=context.reporting_year,
                classification="NEEDS_HUMAN_REVIEW",
                rationale=reason,
                evidence_ids=ev_ids,
            )

        return ComplianceResultRecord(
            result_id=new_id("cres"),
            workflow_run_id=workflow_run_id,
            rule_id=rule["rule_id"],
            company=context.company,
            reporting_year=context.reporting_year,
            classification="DISCLOSED",
            rationale=f"Verified evidence found across {len(ev_ids)} record(s) for {', '.join(required_metrics)}.",
            evidence_ids=ev_ids,
        )

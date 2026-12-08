"""Configurable compliance rule loader supporting BRSR and future frameworks."""

from __future__ import annotations

from typing import Any

from compliance.frameworks.brsr import get_brsr_rules
from core.exceptions import ComplianceError
from database import DatabaseManager, EcoTraceRepository
from database.models import ComplianceRuleRecord

SUPPORTED_FRAMEWORKS: tuple[str, ...] = ("BRSR", "GRI", "IFRS_S1_S2", "ESRS", "GHG_PROTOCOL")


class ComplianceRuleLoader:
    """Loads, seeds, and queries declarative framework rules in SQLite."""

    def __init__(self, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.db = db
        self.repo = repo

    def seed_framework_rules(self, framework: str = "BRSR") -> int:
        fw = framework.strip().upper()
        if fw not in SUPPORTED_FRAMEWORKS:
            raise ComplianceError(f"Unsupported compliance framework '{framework}'.")
        rules: list[ComplianceRuleRecord] = []
        if fw == "BRSR":
            rules = get_brsr_rules()
        for rule in rules:
            self.repo.insert_compliance_rule(rule)
        return len(rules)

    def list_rules(self, framework: str = "BRSR") -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM compliance_rules WHERE UPPER(framework) = UPPER(?) ORDER BY rule_code;",
                (framework,),
            ).fetchall()
        return [dict(r) for r in rows]

"""Citation integrity validator for generated ESG answers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from database import EcoTraceRepository


@dataclass
class CitationCheckResult:
    answer_id: str
    passed: bool
    issues: list[str] = field(default_factory=list)


def validate_answer_citations(
    answer_row: dict[str, Any], repo: EcoTraceRepository
) -> CitationCheckResult:
    """Verify every non-abstained answer cites existing SQLite evidence and source refs."""
    answer_id = str(answer_row.get("answer_id") or "")
    status = str(answer_row.get("answer_status") or answer_row.get("status") or "")
    if status in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}:
        return CitationCheckResult(answer_id=answer_id, passed=True)

    issues: list[str] = []
    ev_ids: list[str] = json.loads(answer_row.get("evidence_ids_json") or "[]")
    if not ev_ids:
        issues.append("Non-abstained answer has zero cited evidence_ids.")
    for eid in ev_ids:
        if repo.get_evidence(eid) is None:
            issues.append(f"Cited evidence_id '{eid}' does not exist in database.")
    if not str(answer_row.get("source_reference") or "").strip():
        issues.append("Missing source_reference (page or sheet/cell provenance).")

    return CitationCheckResult(answer_id=answer_id, passed=(len(issues) == 0), issues=issues)

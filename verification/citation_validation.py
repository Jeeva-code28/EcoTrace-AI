"""Citation integrity, relevance, and metadata alignment validator for generated ESG answers."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from database import EcoTraceRepository

_STOPWORDS: frozenset[str] = frozenset(
    {
        "evidence", "indicates", "total", "reported", "period", "during", "year",
        "company", "organisation", "organization", "were", "was", "are", "the", "and", "for",
    }
)


@dataclass
class CitationCheckResult:
    answer_id: str
    passed: bool
    issues: list[str] = field(default_factory=list)


def _content_tokens(text: str) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(t) >= 3 and t not in _STOPWORDS
    }


def validate_answer_citations(
    answer_row: dict[str, Any],
    repo: EcoTraceRepository,
    *,
    expected_company: str | None = None,
    expected_period: str | None = None,
) -> CitationCheckResult:
    """Verify cited evidence exists, matches source reference, aligns with company/period, and supports answer text."""
    answer_id = str(answer_row.get("answer_id") or "")
    status = str(answer_row.get("answer_status") or answer_row.get("status") or "")
    if status in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}:
        return CitationCheckResult(answer_id=answer_id, passed=True)

    issues: list[str] = []
    ev_ids: list[str] = json.loads(answer_row.get("evidence_ids_json") or "[]")
    if not ev_ids:
        issues.append("Non-abstained answer has zero cited evidence_ids.")
        return CitationCheckResult(answer_id=answer_id, passed=False, issues=issues)

    if not str(answer_row.get("source_reference") or "").strip():
        issues.append("Missing source_reference (page or sheet/cell provenance).")

    cited_records: list[dict[str, Any]] = []
    for eid in ev_ids:
        ev = repo.get_evidence(eid)
        if ev is None:
            issues.append(f"Cited evidence_id '{eid}' does not exist in database.")
        else:
            cited_records.append(ev)

    if cited_records:
        # Check citation-to-answer relevance via token + numeric overlap
        ans_text = str(answer_row.get("answer_text") or "")
        ans_tokens = _content_tokens(ans_text)
        ans_nums = set(re.findall(r"\d+(?:\.\d+)?", ans_text.replace(",", "")))
        ev_haystack = " ".join(
            f"{e.get('metric_name') or ''} {e.get('source_text') or ''}" for e in cited_records
        )
        ev_tokens = _content_tokens(ev_haystack)
        ev_nums = set(re.findall(r"\d+(?:\.\d+)?", ev_haystack.replace(",", "")))

        overlap = len(ans_tokens & ev_tokens)
        if ans_tokens and overlap == 0:
            issues.append("Cited evidence shares zero content terms with generated answer text.")
        if ans_nums and ev_nums and not (ans_nums & ev_nums):
            # Only flag numeric mismatch if answer contains concrete metric figures absent from evidence
            if any(len(n) >= 2 for n in ans_nums):
                issues.append(f"Answer numbers {sorted(ans_nums)[:3]} do not match cited evidence numbers.")

        if expected_company:
            comp_low = expected_company.strip().lower()
            for ev in cited_records:
                ev_comp = str(ev.get("company") or "").strip().lower()
                if ev_comp and ev_comp != comp_low:
                    issues.append(f"Evidence {ev['evidence_id']} company '{ev.get('company')}' != '{expected_company}'.")

        if expected_period:
            per_low = expected_period.strip().lower()
            for ev in cited_records:
                ev_per = str(ev.get("reporting_period") or ev.get("reporting_year") or "").strip().lower()
                if ev_per and per_low not in ev_per and ev_per not in per_low:
                    issues.append(f"Evidence {ev['evidence_id']} period '{ev_per}' != '{expected_period}'.")

    return CitationCheckResult(answer_id=answer_id, passed=(len(issues) == 0), issues=issues)

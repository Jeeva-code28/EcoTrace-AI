"""Deterministic conflict detection across ESG evidence without silent resolution."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from calculations.unit_conversion import convert_decimal, normalize_unit_name
from core.exceptions import CalculationError
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import AuditEventRecord, ConflictRecord

_ESTIMATE_PATTERN = re.compile(r"\b(estimated|estimate|projected|provisional|indicative|proxy)\b", re.I)
_ACTUAL_PATTERN = re.compile(r"\b(actual|audited|verified|metered|measured|invoice)\b", re.I)


def _data_basis(text: str) -> str | None:
    if _ESTIMATE_PATTERN.search(text):
        return "estimated"
    if _ACTUAL_PATTERN.search(text):
        return "actual"
    return None


def _parse_decimal(val: Any) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val).replace(",", "").strip())
    except Exception:
        return None


def classify_evidence_pair(ev_a: dict[str, Any], ev_b: dict[str, Any]) -> str | None:
    """Classify conflict between two evidence records of the same metric, or None if consistent."""
    if ev_a["evidence_id"] == ev_b["evidence_id"]:
        return None

    # 1. Duplicate evidence
    if ev_a.get("content_hash") and ev_a["content_hash"] == ev_b.get("content_hash"):
        return "DUPLICATE_EVIDENCE"

    # 2. Boundary / facility mismatch
    b_a = (ev_a.get("organisational_boundary") or ev_a.get("facility") or "").strip().lower()
    b_b = (ev_b.get("organisational_boundary") or ev_b.get("facility") or "").strip().lower()
    if b_a and b_b and b_a != b_b:
        return "BOUNDARY_MISMATCH"

    # 3. Period mismatch
    p_a = (ev_a.get("reporting_period") or ev_a.get("reporting_year") or "").strip().lower()
    p_b = (ev_b.get("reporting_period") or ev_b.get("reporting_year") or "").strip().lower()
    if p_a and p_b and p_a != p_b:
        return "PERIOD_MISMATCH"

    # 4. Actual vs estimated mismatch
    basis_a = _data_basis(str(ev_a.get("source_text") or ""))
    basis_b = _data_basis(str(ev_b.get("source_text") or ""))
    if basis_a and basis_b and basis_a != basis_b:
        return "ACTUAL_ESTIMATED_MISMATCH"

    # 5. Unit & numeric comparison
    num_a = _parse_decimal(ev_a.get("value_numeric"))
    num_b = _parse_decimal(ev_b.get("value_numeric"))
    unit_a = normalize_unit_name(str(ev_a.get("unit") or ""))
    unit_b = normalize_unit_name(str(ev_b.get("unit") or ""))

    if unit_a and unit_b and unit_a != unit_b:
        # Check if convertible to compare values, else pure unit mismatch
        if num_a is not None and num_b is not None:
            try:
                converted_b = convert_decimal(num_b, unit_b, unit_a)
                if num_a != 0 and abs(num_a - converted_b) / abs(num_a) <= Decimal("0.01"):
                    return "UNIT_MISMATCH"
                return "VALUE_CONFLICT"
            except CalculationError:
                return "UNIT_MISMATCH"
        return "UNIT_MISMATCH"

    if num_a is not None and num_b is not None:
        denom = max(abs(num_a), Decimal("1"))
        if abs(num_a - num_b) / denom > Decimal("0.01"):
            return "VALUE_CONFLICT"

    return None


class ConflictDetector:
    """Scans stored evidence per metric, flags conflicts without choosing winners, and persists them."""

    def __init__(self, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.db = db
        self.repo = repo

    def detect_conflicts(
        self,
        *,
        workflow_run_id: str | None = None,
        company: str | None = None,
        reporting_year: str | None = None,
    ) -> list[ConflictRecord]:
        evidence_rows = self.repo.list_evidence(
            limit=5000,
            company=company,
            reporting_period=reporting_year,
        )
        by_company_metric: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in evidence_rows:
            m = str(row.get("metric_name") or "").strip()
            if not m:
                continue
            comp_key = str(row.get("company") or "__unspecified__").strip().lower()
            by_company_metric.setdefault((comp_key, m), []).append(row)

        # Avoid duplicating already-logged conflict pairs
        with self.db.transaction() as conn:
            existing_pairs = {
                tuple(sorted((r["evidence_a_id"], r["evidence_b_id"])))
                for r in conn.execute("SELECT evidence_a_id, evidence_b_id FROM conflicts;").fetchall()
            }

        detected: list[ConflictRecord] = []
        for (_comp_key, metric_name), rows in by_company_metric.items():
            for i in range(len(rows)):
                for j in range(i + 1, len(rows)):
                    ev_a, ev_b = rows[i], rows[j]
                    pair_key = tuple(sorted((ev_a["evidence_id"], ev_b["evidence_id"])))
                    if pair_key in existing_pairs:
                        continue
                    c_type = classify_evidence_pair(ev_a, ev_b)
                    if not c_type:
                        continue
                    existing_pairs.add(pair_key)
                    severity = (
                        "HIGH"
                        if c_type in {"VALUE_CONFLICT", "BOUNDARY_MISMATCH"}
                        else ("LOW" if c_type == "DUPLICATE_EVIDENCE" else "MEDIUM")
                    )
                    val_a = f"{ev_a.get('value_raw') or ''} {ev_a.get('unit') or ''}".strip() or ev_a["source_text"][:80]
                    val_b = f"{ev_b.get('value_raw') or ''} {ev_b.get('unit') or ''}".strip() or ev_b["source_text"][:80]
                    conflict = ConflictRecord(
                        conflict_id=new_id("conf"),
                        workflow_run_id=workflow_run_id,
                        metric_name=metric_name,
                        conflict_type=c_type,
                        evidence_a_id=ev_a["evidence_id"],
                        evidence_b_id=ev_b["evidence_id"],
                        value_a=val_a,
                        value_b=val_b,
                        details={
                            "severity": severity,
                            "doc_a": ev_a.get("source_document"),
                            "doc_b": ev_b.get("source_document"),
                            "period_a": ev_a.get("reporting_period") or ev_a.get("reporting_year"),
                            "period_b": ev_b.get("reporting_period") or ev_b.get("reporting_year"),
                            "boundary_a": ev_a.get("organisational_boundary") or ev_a.get("facility"),
                            "boundary_b": ev_b.get("organisational_boundary") or ev_b.get("facility"),
                        },
                        status="OPEN",
                    )
                    self.repo.insert_conflict(conflict)
                    detected.append(conflict)

        if detected:
            self.repo.log_audit_event(
                AuditEventRecord(
                    event_id=new_id("evt"),
                    workflow_run_id=workflow_run_id,
                    event_type="CONFLICTS_DETECTED",
                    actor="conflict_detector",
                    summary=f"Flagged {len(detected)} conflict(s) for human review without silent resolution.",
                )
            )
        return detected

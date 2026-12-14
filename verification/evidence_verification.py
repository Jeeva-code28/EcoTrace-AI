"""Evidence verification and human approval / conflict resolution service."""

from __future__ import annotations

import json
from typing import Any

from core.exceptions import SecurityError, ValidationError
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import ApprovalRecord, AuditEventRecord
from verification.citation_validation import CitationCheckResult, validate_answer_citations
from verification.conflict_detection import ConflictDetector


class VerificationService:
    """Runs citation checks, conflict detection, and human approval audit trails."""

    def __init__(self, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.db = db
        self.repo = repo
        self.conflict_detector = ConflictDetector(db, repo)

    def verify_questionnaire_answers(
        self,
        questionnaire_id: str,
        *,
        workflow_run_id: str | None = None,
        company: str | None = None,
        reporting_period: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT a.*, q.question_id
                    FROM answers a
                    INNER JOIN (
                        SELECT question_pk, MAX(rowid) AS max_rowid
                        FROM answers
                        GROUP BY question_pk
                    ) latest ON latest.max_rowid = a.rowid
                    JOIN questions q ON q.id = a.question_pk
                    WHERE q.questionnaire_id = ?;
                    """,
                    (questionnaire_id,),
                ).fetchall()
            ]
        checks: list[CitationCheckResult] = [
            validate_answer_citations(
                r,
                self.repo,
                expected_company=company,
                expected_period=reporting_period,
            )
            for r in rows
        ]
        failed_details: list[dict[str, Any]] = []
        for row, chk in zip(rows, checks):
            if not chk.passed:
                failed_details.append({"answer_id": chk.answer_id, "issues": chk.issues})
                if not row.get("is_locked"):
                    with self.db.transaction() as conn:
                        conn.execute(
                            "UPDATE answers SET status = 'NEEDS_REVIEW', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE answer_id = ?;",
                            (chk.answer_id,),
                        )

        conflicts = self.conflict_detector.detect_conflicts(
            workflow_run_id=workflow_run_id,
            company=company,
            reporting_year=reporting_period,
        )
        passed = sum(1 for c in checks if c.passed)
        return {
            "checked_answers": len(checks),
            "citations_passed": passed,
            "citations_failed": len(checks) - passed,
            "conflicts_detected": len(conflicts),
            "failed_details": failed_details,
        }

    def list_conflicts(
        self,
        status: str | None = None,
        *,
        company: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("c.status = ?")
            params.append(status)
        if company:
            clauses.append("LOWER(COALESCE(e.company, '')) = LOWER(?)")
            params.append(company)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"""
                SELECT c.*, e.company AS evidence_company
                FROM conflicts c
                LEFT JOIN evidence e ON e.evidence_id = c.evidence_a_id
                {where}
                ORDER BY c.created_at DESC;
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def resolve_conflict(
        self,
        *,
        conflict_id: str,
        resolved_value: str,
        reviewer_name: str,
        rationale: str,
        decision: str = "RESOLVED",
    ) -> dict[str, Any]:
        """Resolve an open conflict via explicit human approval, preserving full prior state."""
        if not reviewer_name.strip() or not rationale.strip():
            raise ValidationError("Reviewer name and rationale are required to resolve a conflict.")

        approval_decision = decision if decision in {"APPROVED", "REJECTED", "RESOLVED", "ESCALATED"} else "ESCALATED"

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM conflicts WHERE conflict_id = ?;", (conflict_id,)
            ).fetchone()
            if not row:
                raise ValidationError(f"Conflict '{conflict_id}' not found.")
            prev = dict(row)

            conn.execute(
                """
                UPDATE conflicts
                SET status = ?,
                    resolved_value = ?,
                    resolution_notes = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE conflict_id = ?;
                """,
                (decision, resolved_value, rationale, conflict_id),
            )

        approval = ApprovalRecord(
            approval_id=new_id("appr"),
            target_type="conflict",
            target_id=conflict_id,
            decision=approval_decision,
            reviewer_name=reviewer_name.strip(),
            rationale=rationale.strip(),
            previous_state={
                "status": prev["status"],
                "value_a": prev["value_a"],
                "value_b": prev["value_b"],
                "resolved_value": prev.get("resolved_value"),
            },
            new_state={"status": decision, "action": decision, "resolved_value": resolved_value},
        )
        self.repo.insert_approval(approval)
        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                workflow_run_id=prev.get("workflow_run_id"),
                event_type="CONFLICT_RESOLVED",
                actor=reviewer_name.strip(),
                entity_type="conflict",
                entity_id=conflict_id,
                summary=f"Conflict {conflict_id} ({prev['metric_name']}) marked {decision}: {resolved_value}",
                payload={"rationale": rationale.strip()},
            )
        )
        return {"conflict_id": conflict_id, "status": decision, "approval_id": approval.approval_id}

    def approve_answer(
        self,
        *,
        answer_id: str,
        reviewer_name: str,
        rationale: str,
        decision: str = "APPROVED",
    ) -> dict[str, Any]:
        """Human approval/rejection of a questionnaire answer; locks approved answers."""
        if not reviewer_name.strip() or not rationale.strip():
            raise ValidationError("Reviewer name and rationale are required.")
        new_status = "VERIFIED" if decision == "APPROVED" else "NEEDS_REVIEW"
        lock_flag = 1 if decision == "APPROVED" else 0

        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM answers WHERE answer_id = ?;", (answer_id,)).fetchone()
            if not row:
                raise ValidationError(f"Answer '{answer_id}' not found.")
            prev = dict(row)
            if prev.get("is_locked") and decision != "APPROVED":
                raise SecurityError(
                    f"Answer '{answer_id}' is approved and locked against unapproved modification."
                )
            if decision == "APPROVED":
                cit_check = validate_answer_citations(prev, self.repo)
                if not cit_check.passed or prev.get("status") in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}:
                    raise ValidationError(
                        "Cannot mark answer VERIFIED without valid supporting evidence and citations."
                    )
            conn.execute(
                """
                UPDATE answers
                SET status = ?,
                    is_locked = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE answer_id = ?;
                """,
                (new_status, lock_flag, answer_id),
            )

        approval = ApprovalRecord(
            approval_id=new_id("appr"),
            target_type="answer",
            target_id=answer_id,
            decision=decision,
            reviewer_name=reviewer_name.strip(),
            rationale=rationale.strip(),
            previous_state={"status": prev["status"], "is_locked": prev["is_locked"]},
            new_state={"status": new_status, "is_locked": lock_flag},
        )
        self.repo.insert_approval(approval)
        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                workflow_run_id=prev.get("workflow_run_id"),
                event_type="ANSWER_REVIEWED",
                actor=reviewer_name.strip(),
                entity_type="answer",
                entity_id=answer_id,
                summary=f"Answer {answer_id} marked {decision} -> {new_status}.",
                payload={"rationale": rationale.strip()},
            )
        )
        return {"answer_id": answer_id, "status": new_status, "approval_id": approval.approval_id}

    def update_answer_text(
        self,
        *,
        answer_id: str,
        new_answer_text: str,
        editor_name: str,
        rationale: str,
    ) -> dict[str, Any]:
        """Allow human reviewer to edit an unlocked answer while preserving audit history."""
        if not new_answer_text.strip() or not editor_name.strip():
            raise ValidationError("Edited answer text and editor name are required.")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM answers WHERE answer_id = ?;", (answer_id,)).fetchone()
            if not row:
                raise ValidationError(f"Answer '{answer_id}' not found.")
            prev = dict(row)
            if prev.get("is_locked"):
                raise SecurityError(f"Answer '{answer_id}' is approved and locked against editing.")
            conn.execute(
                """
                UPDATE answers
                SET answer_text = ?,
                    status = 'NEEDS_REVIEW',
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE answer_id = ?;
                """,
                (new_answer_text.strip(), answer_id),
            )
        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                workflow_run_id=prev.get("workflow_run_id"),
                event_type="ANSWER_EDITED",
                actor=editor_name.strip(),
                entity_type="answer",
                entity_id=answer_id,
                summary=f"Edited answer {answer_id} ({rationale.strip() or 'manual refinement'}).",
                payload={"previous_text": prev["answer_text"][:300], "new_text": new_answer_text.strip()[:300]},
            )
        )
        return {"answer_id": answer_id, "status": "NEEDS_REVIEW"}

    def bulk_approve_eligible_answers(
        self,
        *,
        questionnaire_id: str,
        reviewer_name: str,
        rationale: str,
        min_confidence: float = 0.60,
    ) -> dict[str, int]:
        """Bulk-approve ONLY answers that pass citation checks and meet confidence threshold."""
        if not reviewer_name.strip() or not rationale.strip():
            raise ValidationError("Reviewer name and rationale are required for bulk approval.")
        with self.db.transaction() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT a.*
                    FROM answers a
                    INNER JOIN (
                        SELECT question_pk, MAX(rowid) AS max_rowid
                        FROM answers
                        GROUP BY question_pk
                    ) latest ON latest.max_rowid = a.rowid
                    JOIN questions q ON q.id = a.question_pk
                    WHERE q.questionnaire_id = ? AND a.status = 'NEEDS_REVIEW' AND a.is_locked = 0;
                    """,
                    (questionnaire_id,),
                ).fetchall()
            ]
        approved = 0
        skipped = 0
        for row in rows:
            cit = validate_answer_citations(row, self.repo)
            if cit.passed and float(row.get("confidence") or 0.0) >= min_confidence:
                self.approve_answer(
                    answer_id=row["answer_id"],
                    reviewer_name=reviewer_name,
                    rationale=f"[Bulk Approved >= {min_confidence}] {rationale}",
                    decision="APPROVED",
                )
                approved += 1
            else:
                skipped += 1
        return {"approved_count": approved, "skipped_count": skipped}

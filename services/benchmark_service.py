"""Ground-truth benchmark evaluation and live dashboard KPI computation service."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from calculations import EmissionsCalculator, FactorRepository
from core.config import PROJECT_ROOT, Settings
from database import DatabaseManager, EcoTraceRepository
from services.questionnaire_service import QuestionnaireService
from verification.citation_validation import validate_answer_citations
from verification.conflict_detection import classify_evidence_pair

DEFAULT_BENCHMARK_PATH: Path = PROJECT_ROOT / "data" / "benchmark" / "ground_truth_benchmark.json"


@dataclass
class EvaluationMetricsSummary:
    """Honest evaluation metrics (displays NOT EVALUATED when sample size is 0)."""

    extraction_accuracy_pct: float | None
    questionnaire_accuracy_pct: float | None
    evidence_coverage_pct: float | None
    validation_pass_rate_pct: float | None
    benchmark_sample_size: int = 0
    extraction_sample_size: int = 0
    answered_count: int = 0
    total_questions: int = 0
    mapped_count: int = 0
    verified_count: int = 0
    unsupported_count: int = 0
    total_conflicts: int = 0
    false_positive_conflict_rate_pct: float | None = None
    total_calculations: int = 0
    calculation_validation_rate_pct: float | None = None
    agent_runs_executed: int = 0
    agent_success_rate_pct: float | None = None
    details: list[dict[str, Any]] = field(default_factory=list)


class BenchmarkService:
    """Computes genuine database metrics and runs reproducible ground-truth evaluations."""

    def __init__(self, settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.settings = settings
        self.db = db
        self.repo = repo

    def compute_live_coverage_and_validation(
        self,
        *,
        questionnaire_id: str | None = None,
        company: str | None = None,
    ) -> tuple[float | None, float | None, int, int]:
        """Compute evidence coverage and citation validation pass rate strictly from SQLite."""
        stats = self.compute_validation_telemetry(questionnaire_id=questionnaire_id, company=company)
        return (
            stats["evidence_coverage_pct"],
            stats["validation_pass_rate_pct"],
            stats["answered_count"],
            stats["total_questions"],
        )

    def compute_validation_telemetry(
        self,
        *,
        questionnaire_id: str | None = None,
        company: str | None = None,
    ) -> dict[str, Any]:
        """Compute all Phase 8 validation metrics honestly from SQLite tables."""
        qids: list[str] | None = None
        if questionnaire_id:
            qids = [questionnaire_id]
        elif company:
            qids = [q["questionnaire_id"] for q in self.repo.list_questionnaires(company=company)]

        with self.db.transaction() as conn:
            if qids is not None:
                if not qids:
                    total_q, mapped_q, latest_answers = 0, 0, []
                else:
                    ph = ",".join("?" for _ in qids)
                    total_q = int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM questions WHERE questionnaire_id IN ({ph});",
                            qids,
                        ).fetchone()[0]
                    )
                    mapped_q = int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM questions WHERE questionnaire_id IN ({ph}) AND COALESCE(TRIM(mapped_metric), '') != '';",
                            qids,
                        ).fetchone()[0]
                    )
                    latest_answers = [
                        dict(r)
                        for r in conn.execute(
                            f"""
                            SELECT a.*
                            FROM answers a
                            JOIN questions q ON q.id = a.question_pk
                            INNER JOIN (
                                SELECT question_pk, MAX(rowid) AS max_rowid
                                FROM answers
                                GROUP BY question_pk
                            ) latest ON latest.max_rowid = a.rowid
                            WHERE q.questionnaire_id IN ({ph});
                            """,
                            qids,
                        ).fetchall()
                    ]
            else:
                total_q = int(conn.execute("SELECT COUNT(*) FROM questions;").fetchone()[0])
                mapped_q = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM questions WHERE COALESCE(TRIM(mapped_metric), '') != '';"
                    ).fetchone()[0]
                )
                latest_answers = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT a.*
                        FROM answers a
                        INNER JOIN (
                            SELECT question_pk, MAX(rowid) AS max_rowid
                            FROM answers
                            GROUP BY question_pk
                        ) latest ON latest.max_rowid = a.rowid;
                        """
                    ).fetchall()
                ]

            conflicts = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT c.*
                    FROM conflicts c
                    LEFT JOIN evidence e ON e.evidence_id = c.evidence_a_id
                    WHERE (? IS NULL OR LOWER(COALESCE(e.company, '')) = LOWER(?));
                    """,
                    (company, company),
                ).fetchall()
            ]
            calcs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM calculations WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?));",
                    (company, company),
                ).fetchall()
            ]
            agent_runs = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT ar.status
                    FROM agent_runs ar
                    JOIN workflow_runs wf ON wf.workflow_run_id = ar.workflow_run_id
                    WHERE (? IS NULL OR LOWER(COALESCE(wf.company, '')) = LOWER(?));
                    """,
                    (company, company),
                ).fetchall()
            ]

        if not latest_answers:
            ev_coverage = None
            val_rate = None
            answered_cnt = 0
            verified_cnt = 0
            unsupported_cnt = 0
        else:
            answered = [
                a
                for a in latest_answers
                if a.get("status") not in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}
            ]
            answered_cnt = len(answered)
            verified_cnt = sum(1 for a in latest_answers if a.get("status") == "VERIFIED")
            if answered:
                with_ev = sum(1 for a in answered if len(json.loads(a.get("evidence_ids_json") or "[]")) > 0)
                ev_coverage = round((with_ev / len(answered)) * 100.0, 2)
            else:
                ev_coverage = None

            checks = [validate_answer_citations(a, self.repo) for a in latest_answers]
            val_rate = round((sum(1 for c in checks if c.passed) / len(checks)) * 100.0, 2)
            unsupported_cnt = sum(
                1
                for a, chk in zip(latest_answers, checks)
                if a.get("status") in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"} or not chk.passed
            )

        # False-positive conflict rate (human-dismissed or non-comparable extraction-noise pairs)
        fp_rate: float | None = None
        if conflicts:
            fp_count = 0
            for c in conflicts:
                if c.get("status") in {"FALSE_POSITIVE", "COMPARABILITY_MISMATCH"}:
                    fp_count += 1
                    continue
                ev_a = self.repo.get_evidence(c["evidence_a_id"])
                ev_b = self.repo.get_evidence(c["evidence_b_id"])
                if ev_a and ev_b and classify_evidence_pair(ev_a, ev_b) is None:
                    fp_count += 1
            fp_rate = round((fp_count / len(conflicts)) * 100.0, 2)

        # Calculation validation rate via independent Decimal recomputation
        calc_rate: float | None = None
        calc_verified_rows = [c for c in calcs if c.get("status") == "CALCULATED"]
        if calc_verified_rows:
            factor_repo = FactorRepository(self.db, self.repo)
            calculator = EmissionsCalculator(factor_repo)
            factors_by_id = {f["factor_id"]: f for f in factor_repo.list_factors()}
            repro = 0
            for c in calc_verified_rows:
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
                        repro += 1
                except Exception:
                    continue
            calc_rate = round((repro / len(calc_verified_rows)) * 100.0, 2)

        # Agent execution success rate (non-skipped completed vs failed)
        executed_runs = [r for r in agent_runs if r.get("status") in {"COMPLETED", "FAILED"}]
        agent_rate: float | None = None
        if executed_runs:
            ok_runs = sum(1 for r in executed_runs if r.get("status") == "COMPLETED")
            agent_rate = round((ok_runs / len(executed_runs)) * 100.0, 2)

        return {
            "evidence_coverage_pct": ev_coverage,
            "validation_pass_rate_pct": val_rate,
            "answered_count": answered_cnt,
            "total_questions": total_q,
            "mapped_count": mapped_q,
            "verified_count": verified_cnt,
            "unsupported_count": unsupported_cnt,
            "total_conflicts": len(conflicts),
            "false_positive_conflict_rate_pct": fp_rate,
            "total_calculations": len(calc_verified_rows),
            "calculation_validation_rate_pct": calc_rate,
            "agent_runs_executed": len(executed_runs),
            "agent_success_rate_pct": agent_rate,
        }

    def evaluate_ground_truth(
        self,
        *,
        questionnaire_id: str | None = None,
        company: str | None = None,
        benchmark_path: Path = DEFAULT_BENCHMARK_PATH,
    ) -> EvaluationMetricsSummary:
        """Evaluate extraction and questionnaire accuracy against verified ground truth."""
        tel = self.compute_validation_telemetry(
            questionnaire_id=questionnaire_id,
            company=company,
        )
        ev_cov = tel["evidence_coverage_pct"]
        val_rate = tel["validation_pass_rate_pct"]
        answered_cnt = tel["answered_count"]
        total_q = tel["total_questions"]

        common_kwargs = dict(
            evidence_coverage_pct=ev_cov,
            validation_pass_rate_pct=val_rate,
            answered_count=answered_cnt,
            total_questions=total_q,
            mapped_count=tel["mapped_count"],
            verified_count=tel["verified_count"],
            unsupported_count=tel["unsupported_count"],
            total_conflicts=tel["total_conflicts"],
            false_positive_conflict_rate_pct=tel["false_positive_conflict_rate_pct"],
            total_calculations=tel["total_calculations"],
            calculation_validation_rate_pct=tel["calculation_validation_rate_pct"],
            agent_runs_executed=tel["agent_runs_executed"],
            agent_success_rate_pct=tel["agent_success_rate_pct"],
        )

        if not benchmark_path.exists():
            return EvaluationMetricsSummary(
                extraction_accuracy_pct=None,
                questionnaire_accuracy_pct=None,
                **common_kwargs,
            )

        data = json.loads(benchmark_path.read_text(encoding="utf-8"))
        demo_company = str(data.get("source_company") or "").strip().lower()
        if company and demo_company and company.strip().lower() != demo_company:
            return EvaluationMetricsSummary(
                extraction_accuracy_pct=None,
                questionnaire_accuracy_pct=None,
                **common_kwargs,
            )

        ext_cases: list[dict[str, Any]] = data.get("extraction_fields", [])
        q_cases: list[dict[str, Any]] = data.get("questionnaire_items", [])

        # 1. Extraction accuracy over real ingested evidence
        all_ev = self.repo.list_evidence(limit=5000, company=company)
        ext_correct = 0
        for item in ext_cases:
            expected_sub = str(item.get("expected_value_substring") or "").lower()
            expected_metric = str(item.get("metric_name") or "").lower()
            matched = any(
                expected_sub in str(e.get("source_text") or "").lower()
                and (not expected_metric or expected_metric in str(e.get("metric_name") or "").lower() or expected_metric in str(e.get("source_text") or "").lower())
                for e in all_ev
            )
            if matched:
                ext_correct += 1
        ext_acc = round((ext_correct / len(ext_cases)) * 100.0, 2) if ext_cases else None

        # 2. Questionnaire auto-fill accuracy (correct answers + correct abstentions)
        q_acc: float | None = None
        details: list[dict[str, Any]] = []
        if q_cases and questionnaire_id:
            q_svc = QuestionnaireService(self.settings, self.db, self.repo, enable_semantic=False)
            rows = q_svc.get_questionnaire_answers(questionnaire_id)
            by_qid = {r["question_id"]: r for r in rows}
            q_correct = 0
            for case in q_cases:
                qid = case["question_id"]
                row = by_qid.get(qid)
                expect_abstain = bool(case.get("expect_abstention", False))
                expected_tokens = [str(t).lower() for t in case.get("expected_substrings", [])]
                passed = False
                actual_status = row.get("answer_status") if row else "NOT_RUN"
                actual_text = str(row.get("answer_text") or "") if row else ""
                if row:
                    if expect_abstain:
                        passed = actual_status in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}
                    else:
                        norm_ans = re.sub(r"\s+", " ", actual_text.lower())
                        passed = (
                            actual_status not in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}
                            and all(tok in norm_ans for tok in expected_tokens)
                        )
                if passed:
                    q_correct += 1
                details.append(
                    {
                        "question_id": qid,
                        "expect_abstention": expect_abstain,
                        "actual_status": actual_status,
                        "passed": passed,
                    }
                )
            q_acc = round((q_correct / len(q_cases)) * 100.0, 2)

        return EvaluationMetricsSummary(
            extraction_accuracy_pct=ext_acc,
            questionnaire_accuracy_pct=q_acc,
            benchmark_sample_size=len(q_cases),
            extraction_sample_size=len(ext_cases),
            details=details,
            **common_kwargs,
        )

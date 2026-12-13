"""Ground-truth benchmark evaluation and live dashboard KPI computation service."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT, Settings
from database import DatabaseManager, EcoTraceRepository
from services.questionnaire_service import QuestionnaireService
from verification.citation_validation import validate_answer_citations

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
        qids: list[str] | None = None
        if questionnaire_id:
            qids = [questionnaire_id]
        elif company:
            qids = [q["questionnaire_id"] for q in self.repo.list_questionnaires(company=company)]

        with self.db.transaction() as conn:
            if qids is not None:
                if not qids:
                    return None, None, 0, 0
                ph = ",".join("?" for _ in qids)
                total_q = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM questions WHERE questionnaire_id IN ({ph});",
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
        if not latest_answers:
            return None, None, 0, total_q

        answered = [
            a
            for a in latest_answers
            if a.get("status") not in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}
        ]
        if answered:
            with_ev = sum(1 for a in answered if len(json.loads(a.get("evidence_ids_json") or "[]")) > 0)
            ev_coverage = round((with_ev / len(answered)) * 100.0, 2)
        else:
            ev_coverage = None

        checks = [validate_answer_citations(a, self.repo) for a in latest_answers]
        val_rate = round((sum(1 for c in checks if c.passed) / len(checks)) * 100.0, 2)
        return ev_coverage, val_rate, len(answered), total_q

    def evaluate_ground_truth(
        self,
        *,
        questionnaire_id: str | None = None,
        company: str | None = None,
        benchmark_path: Path = DEFAULT_BENCHMARK_PATH,
    ) -> EvaluationMetricsSummary:
        """Evaluate extraction and questionnaire accuracy against verified ground truth."""
        ev_cov, val_rate, answered_cnt, total_q = self.compute_live_coverage_and_validation(
            questionnaire_id=questionnaire_id,
            company=company,
        )

        if not benchmark_path.exists():
            return EvaluationMetricsSummary(
                extraction_accuracy_pct=None,
                questionnaire_accuracy_pct=None,
                evidence_coverage_pct=ev_cov,
                validation_pass_rate_pct=val_rate,
                answered_count=answered_cnt,
                total_questions=total_q,
            )

        data = json.loads(benchmark_path.read_text(encoding="utf-8"))
        demo_company = str(data.get("source_company") or "").strip().lower()
        if company and demo_company and company.strip().lower() != demo_company:
            return EvaluationMetricsSummary(
                extraction_accuracy_pct=None,
                questionnaire_accuracy_pct=None,
                evidence_coverage_pct=ev_cov,
                validation_pass_rate_pct=val_rate,
                answered_count=answered_cnt,
                total_questions=total_q,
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
            evidence_coverage_pct=ev_cov,
            validation_pass_rate_pct=val_rate,
            benchmark_sample_size=len(q_cases),
            extraction_sample_size=len(ext_cases),
            answered_count=answered_cnt,
            total_questions=total_q,
            details=details,
        )

"""Auditable ESG report generation service (Markdown, HTML, and safe CSV exports)."""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openpyxl

from core.config import Settings
from core.security import escape_html, safe_resolve_path, sanitize_csv_cell
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import AuditEventRecord
from services.questionnaire_service import QuestionnaireService


@dataclass
class GeneratedReportFiles:
    report_id: str
    markdown_path: Path
    html_path: Path
    csv_path: Path | None
    xlsx_path: Path | None
    summary: str


class ReportService:
    """Generates verified Markdown, HTML, and CSV ESG reports strictly from SQLite records."""

    def __init__(self, settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
        self.settings = settings
        self.db = db
        self.repo = repo

    def _report_folder(self, company: str | None, reporting_period: str | None) -> Path:
        comp_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (company or "").strip()).strip("_").lower() or "_all_entities"
        per_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (reporting_period or "").strip()).strip("_").lower() or "_all_periods"
        target_dir = safe_resolve_path(self.settings.reports_dir, f"{comp_slug}/{per_slug}")
        target_dir.mkdir(parents=True, exist_ok=True)
        return target_dir

    def generate_esg_report(
        self,
        *,
        company: str | None = None,
        reporting_period: str | None = None,
        questionnaire_id: str | None = None,
        workflow_run_id: str | None = None,
        framework: str = "BRSR",
        approval_scope: str = "ALL",
    ) -> GeneratedReportFiles:
        self.settings.ensure_runtime_directories()
        report_dir = self._report_folder(company, reporting_period)
        report_id = new_id("rep")
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        counts = self.repo.get_dashboard_counts(company=company, reporting_period=reporting_period)

        with self.db.transaction() as conn:
            if workflow_run_id:
                calcs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM calculations WHERE workflow_run_id = ? ORDER BY created_at DESC LIMIT 50;",
                        (workflow_run_id,),
                    ).fetchall()
                ]
                comp_rows = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT cr.*, r.rule_code, r.title, r.framework
                        FROM compliance_results cr
                        JOIN compliance_rules r ON r.rule_id = cr.rule_id
                        WHERE cr.workflow_run_id = ?
                        ORDER BY r.rule_code ASC;
                        """,
                        (workflow_run_id,),
                    ).fetchall()
                ]
            else:
                calcs = []
                comp_rows = []
            if not calcs:
                calcs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM calculations WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?)) ORDER BY created_at DESC LIMIT 50;",
                        (company, company),
                    ).fetchall()
                ]
            if not comp_rows:
                comp_rows = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT cr.*, r.rule_code, r.title, r.framework
                        FROM compliance_results cr
                        JOIN compliance_rules r ON r.rule_id = cr.rule_id
                        WHERE (? IS NULL OR LOWER(COALESCE(cr.company, '')) = LOWER(?))
                        ORDER BY r.rule_code ASC;
                        """,
                        (company, company),
                    ).fetchall()
                ]
            conflicts = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT c.*
                    FROM conflicts c
                    LEFT JOIN evidence e ON e.evidence_id = c.evidence_a_id
                    WHERE (? IS NULL OR LOWER(COALESCE(e.company, '')) = LOWER(?))
                    ORDER BY c.created_at DESC
                    LIMIT 50;
                    """,
                    (company, company),
                ).fetchall()
            ]
            approvals = self.repo.list_approvals(
                company=company,
                questionnaire_id=questionnaire_id,
                limit=50,
            )

        csv_path: Path | None = None
        qnr_rows: list[dict[str, Any]] = []
        if questionnaire_id:
            q_svc = QuestionnaireService(self.settings, self.db, self.repo, enable_semantic=False)
            raw_qnr_rows = q_svc.get_questionnaire_answers(questionnaire_id)
            if approval_scope == "VERIFIED_ONLY":
                qnr_rows = [r for r in raw_qnr_rows if r.get("answer_status") == "VERIFIED"]
            else:
                qnr_rows = raw_qnr_rows
            csv_text = q_svc.export_answers_csv(questionnaire_id, approval_scope=approval_scope)
            csv_path = report_dir / f"{report_id}_questionnaire.csv"
            csv_path.write_text(csv_text, encoding="utf-8")

        ev_rows = self.repo.list_evidence(limit=2000, company=company, reporting_period=reporting_period)
        pillar_counts = {"Environmental": 0, "Social": 0, "Governance": 0, "General ESG": 0}
        for e in ev_rows:
            cat = e.get("metric_category") or "General ESG"
            pillar_counts[cat] = pillar_counts.get(cat, 0) + 1
        missing_disclosures = [r for r in comp_rows if r["classification"] in {"MISSING_DISCLOSURE", "POTENTIAL_NON_COMPLIANCE"}]

        md_lines = [
            "# EcoTrace AI — Verifiable ESG Intelligence Report",
            "",
            f"- **Report ID:** `{report_id}`",
            f"- **Generated:** {now_utc}",
            f"- **Company:** {company or 'All Indexed Entities'}",
            f"- **Reporting Period:** {reporting_period or 'All Periods'}",
            f"- **Framework Scope:** `{framework}`",
            f"- **Approval Filter:** `{approval_scope}`",
            f"- **Workflow Run:** `{workflow_run_id or 'Ad-hoc'}`",
            "",
            "## 1. Platform Evidence & ESG Pillar Summary",
            f"- Documents indexed: **{counts['documents']}**",
            f"- Evidence records extracted: **{counts['evidence']}** (Env: {pillar_counts['Environmental']}, Soc: {pillar_counts['Social']}, Gov: {pillar_counts['Governance']})",
            f"- Calculations logged: **{counts['calculations']}**",
            f"- Open conflicts awaiting human review: **{counts['open_conflicts']}**",
            "",
            "## 2. Deterministic GHG Emissions Calculations",
        ]
        if calcs:
            md_lines.append("| Scope | Activity | Output (tCO2e) | Status | Factor Source |")
            md_lines.append("| :--- | :--- | :--- | :--- | :--- |")
            for c in calcs[:20]:
                md_lines.append(
                    f"| {c['scope']} | {c['activity_name']} ({c['activity_value']} {c['original_unit']}) "
                    f"| {c.get('output_tco2e') or 'N/A'} | {c['status']} | {c.get('factor_source') or 'N/A'} |"
                )
        else:
            md_lines.append("_No calculations recorded yet._")

        md_lines.extend(["", "## 3. Compliance Evaluation Summary"])
        if comp_rows:
            md_lines.append("| Rule | Title | Classification | Rationale |")
            md_lines.append("| :--- | :--- | :--- | :--- |")
            for r in comp_rows[:30]:
                md_lines.append(
                    f"| {r['rule_code']} | {r['title']} | **{r['classification']}** | {r['rationale']} |"
                )
        else:
            md_lines.append("_No compliance evaluations recorded yet._")

        md_lines.extend(["", "## 4. Missing Disclosures & Compliance Gaps"])
        if missing_disclosures:
            for mr in missing_disclosures[:30]:
                md_lines.append(f"- `{mr['rule_code']}` (**{mr['classification']}**): {mr['title']} — {mr['rationale']}")
        else:
            md_lines.append("_No missing disclosures flagged in evaluated rules._")

        md_lines.extend(["", "## 5. Conflicts & Human Escalations"])
        if conflicts:
            for cf in conflicts[:20]:
                md_lines.append(
                    f"- **{cf['conflict_type']}** on `{cf['metric_name']}` ({cf['status']}): "
                    f"Value A=`{cf.get('value_a')}` vs Value B=`{cf.get('value_b')}`"
                )
        else:
            md_lines.append("_No conflicts flagged._")

        if qnr_rows:
            answered = sum(1 for r in qnr_rows if r.get("answer_status") not in (None, "INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"))
            md_lines.extend(
                [
                    "",
                    "## 6. Questionnaire Coverage Summary",
                    f"- Total questions: **{len(qnr_rows)}**",
                    f"- Evidence-backed answers: **{answered}**",
                ]
            )

        approvals_section = 7 if qnr_rows else 6
        md_lines.extend(["", f"## {approvals_section}. Human Approvals & Governance"])
        if approvals:
            for ap in approvals[:20]:
                md_lines.append(
                    f"- `{ap['target_type']}:{ap['target_id']}` -> **{ap['decision']}** by {ap['reviewer_name']} ({ap['rationale']})"
                )
        else:
            md_lines.append("_No human approvals recorded yet._")

        md_content = "\n".join(md_lines)
        md_path = report_dir / f"{report_id}_esg_report.md"
        md_path.write_text(md_content, encoding="utf-8")

        html_body = "\n".join(
            [
                "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
                "<title>EcoTrace AI ESG Audit Report</title>",
                "<style>body{font-family:Segoe UI,Arial,sans-serif;background:#F7F9F7;color:#142542;margin:2rem;}"
                "h1,h2{color:#142542;}table{border-collapse:collapse;width:100%;margin:1rem 0;background:#fff;}"
                "th,td{border:1px solid #E8ECEA;padding:8px;text-align:left;}th{background:#142542;color:#fff;}</style>",
                "</head><body>",
                f"<h1>EcoTrace AI — ESG Audit Report ({escape_html(report_id)})</h1>",
                f"<p><strong>Company:</strong> {escape_html(company or 'All')} | "
                f"<strong>Period:</strong> {escape_html(reporting_period or 'All')} | "
                f"<strong>Generated:</strong> {escape_html(now_utc)}</p>",
                f"<p>Documents: {counts['documents']} | Evidence: {counts['evidence']} | Open Conflicts: {counts['open_conflicts']}</p>",
                "<h2>Calculations</h2><table><tr><th>Scope</th><th>Activity</th><th>tCO2e</th><th>Status</th></tr>",
                *[
                    f"<tr><td>{escape_html(c['scope'])}</td><td>{escape_html(c['activity_name'])}</td>"
                    f"<td>{escape_html(c.get('output_tco2e') or 'N/A')}</td><td>{escape_html(c['status'])}</td></tr>"
                    for c in calcs[:20]
                ],
                "</table><h2>Compliance</h2><table><tr><th>Rule</th><th>Title</th><th>Classification</th></tr>",
                *[
                    f"<tr><td>{escape_html(r['rule_code'])}</td><td>{escape_html(r['title'])}</td>"
                    f"<td>{escape_html(r['classification'])}</td></tr>"
                    for r in comp_rows[:30]
                ],
                "</table></body></html>",
            ]
        )
        html_path = report_dir / f"{report_id}_esg_report.html"
        html_path.write_text(html_body, encoding="utf-8")

        xlsx_bytes = self.export_esg_excel_bytes(
            company=company,
            reporting_period=reporting_period,
            questionnaire_id=questionnaire_id,
            approval_scope=approval_scope,
        )
        xlsx_path = report_dir / f"{report_id}_esg_audit.xlsx"
        xlsx_path.write_bytes(xlsx_bytes)

        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                workflow_run_id=workflow_run_id,
                event_type="REPORT_GENERATED",
                actor="report_generation",
                entity_type="report",
                entity_id=report_id,
                summary=f"Generated Markdown/HTML/XLSX ESG report '{md_path.name}'.",
                payload={
                    "company": company,
                    "reporting_period": reporting_period,
                    "markdown_path": str(md_path),
                    "html_path": str(html_path),
                    "csv_path": str(csv_path) if csv_path else None,
                    "xlsx_path": str(xlsx_path),
                },
            )
        )
        return GeneratedReportFiles(
            report_id=report_id,
            markdown_path=md_path,
            html_path=html_path,
            csv_path=csv_path,
            xlsx_path=xlsx_path,
            summary=f"Generated ESG report {report_id} ({md_path.name}).",
        )

    def export_esg_excel_bytes(
        self,
        *,
        company: str | None = None,
        reporting_period: str | None = None,
        questionnaire_id: str | None = None,
        approval_scope: str = "ALL",
    ) -> bytes:
        """Build a multi-sheet auditable Excel (.xlsx) ESG workbook from SQLite records."""
        counts = self.repo.get_dashboard_counts(company=company, reporting_period=reporting_period)
        wb = openpyxl.Workbook()

        ws_sum = wb.active
        ws_sum.title = "Executive_Summary"
        ws_sum.append(["Metric", "Value"])
        ws_sum.append(["Entity", sanitize_csv_cell(company or "All Indexed Entities")])
        ws_sum.append(["Reporting Period", sanitize_csv_cell(reporting_period or "All Periods")])
        for k, v in counts.items():
            ws_sum.append([k, v])

        with self.db.transaction() as conn:
            calcs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM calculations WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?)) ORDER BY created_at DESC;",
                    (company, company),
                ).fetchall()
            ]
            comps = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT cr.*, r.rule_code, r.title, r.framework
                    FROM compliance_results cr
                    JOIN compliance_rules r ON r.rule_id = cr.rule_id
                    WHERE (? IS NULL OR LOWER(COALESCE(cr.company, '')) = LOWER(?))
                    ORDER BY r.rule_code ASC;
                    """,
                    (company, company),
                ).fetchall()
            ]
            confs = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT c.*
                    FROM conflicts c
                    LEFT JOIN evidence e ON e.evidence_id = c.evidence_a_id
                    WHERE (? IS NULL OR LOWER(COALESCE(e.company, '')) = LOWER(?))
                    ORDER BY c.created_at DESC;
                    """,
                    (company, company),
                ).fetchall()
            ]

        ws_calc = wb.create_sheet("GHG_Calculations")
        ws_calc.append(["ID", "Scope", "Methodology", "Activity", "Converted", "Factor", "Output_tCO2e", "Status", "Factor_Source"])
        for c in calcs:
            ws_calc.append(
                [
                    c["calculation_id"],
                    c["scope"],
                    c["methodology"],
                    f"{c['activity_value']} {c['original_unit']}",
                    f"{c['converted_value']} {c['converted_unit']}",
                    c.get("emission_factor_value") or "N/A",
                    c.get("output_tco2e") or "N/A",
                    c["status"],
                    sanitize_csv_cell(c.get("factor_source") or "N/A"),
                ]
            )

        ws_comp = wb.create_sheet("Compliance_Results")
        ws_comp.append(["Framework", "Rule", "Title", "Classification", "Rationale"])
        for r in comps:
            ws_comp.append(
                [
                    r["framework"],
                    r["rule_code"],
                    sanitize_csv_cell(r["title"]),
                    r["classification"],
                    sanitize_csv_cell(r["rationale"]),
                ]
            )

        ws_conf = wb.create_sheet("Conflicts")
        ws_conf.append(["Conflict_ID", "Metric", "Type", "Value_A", "Value_B", "Status", "Resolved_Value"])
        for cf in confs:
            ws_conf.append(
                [
                    cf["conflict_id"],
                    sanitize_csv_cell(cf["metric_name"]),
                    cf["conflict_type"],
                    sanitize_csv_cell(cf.get("value_a")),
                    sanitize_csv_cell(cf.get("value_b")),
                    cf["status"],
                    sanitize_csv_cell(cf.get("resolved_value")),
                ]
            )

        if questionnaire_id:
            q_svc = QuestionnaireService(self.settings, self.db, self.repo, enable_semantic=False)
            q_rows = q_svc.get_questionnaire_answers(questionnaire_id)
            if approval_scope == "VERIFIED_ONLY":
                q_rows = [r for r in q_rows if r.get("answer_status") == "VERIFIED"]
            ws_q = wb.create_sheet("Questionnaire_Answers")
            ws_q.append(["Question_ID", "Category", "Question", "Answer", "Status", "Confidence", "Source_Reference"])
            for qr in q_rows:
                ws_q.append(
                    [
                        sanitize_csv_cell(qr.get("question_id")),
                        sanitize_csv_cell(qr.get("category")),
                        sanitize_csv_cell(qr.get("question_text")),
                        sanitize_csv_cell(qr.get("answer_text") or ""),
                        sanitize_csv_cell(qr.get("answer_status") or "NOT_PROCESSED"),
                        float(qr.get("confidence") or 0.0),
                        sanitize_csv_cell(qr.get("source_reference") or ""),
                    ]
                )

        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()

    def list_generated_reports(self, limit: int = 25, *, company: str | None = None) -> list[dict[str, Any]]:
        """Return versioned report generation history from audit_events."""
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT event_id, entity_id, actor, summary, payload_json, created_at
                FROM audit_events
                WHERE event_type = 'REPORT_GENERATED'
                ORDER BY created_at DESC
                LIMIT ?;
                """,
                (limit * 3 if company else limit,),
            ).fetchall()
        filtered_rows = []
        for r in rows:
            payload = json.loads(r["payload_json"] or "{}")
            if company and (payload.get("company") or "").strip().lower() != company.strip().lower():
                continue
            filtered_rows.append((r, payload))
            if len(filtered_rows) >= limit:
                break

        history: list[dict[str, Any]] = []
        for idx, (r, payload) in enumerate(filtered_rows, start=1):
            history.append(
                {
                    "version": f"v{len(filtered_rows) - idx + 1}",
                    "report_id": r["entity_id"],
                    "company": payload.get("company") or "All Entities",
                    "reporting_period": payload.get("reporting_period") or "All Periods",
                    "generated_at": r["created_at"],
                    "actor": r["actor"],
                    "summary": r["summary"],
                    "markdown_path": payload.get("markdown_path"),
                    "html_path": payload.get("html_path"),
                    "csv_path": payload.get("csv_path"),
                    "xlsx_path": payload.get("xlsx_path"),
                }
            )
        return history

"""Page 7: Audit & Reporting — versioned report preview, traceability explorer, and Excel/CSV/HTML/MD exports."""

from __future__ import annotations

import json
import streamlit as st

from core.config import Settings
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import paginate_items, render_page_header
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from services.evidence_service import EvidenceService
from services.questionnaire_service import QuestionnaireService
from services.report_service import ReportService
from services.workflow_service import WorkflowService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Audit Lineage & Verifiable Reporting",
        "Report version history, live report preview, end-to-end evidence traceability, and multi-format exports.",
        tag="AUDIT TRAIL & EXPORTS",
    )

    rep_svc = ReportService(settings, db, repo)
    wf_svc = WorkflowService(settings, db, repo)
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    ev_svc = EvidenceService(repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Reports export strictly from the chosen entity/period and save cleanly under reports/<entity>/<period>/.")

    with db.transaction() as conn:
        qnrs = [dict(r) for r in conn.execute("SELECT questionnaire_id, name FROM questionnaires ORDER BY created_at DESC;").fetchall()]
        approvals = [dict(r) for r in conn.execute("SELECT * FROM approvals ORDER BY created_at DESC LIMIT 100;").fetchall()]
    qnr_map = {"None": None, **{f"{q['name']} ({q['questionnaire_id']})": q["questionnaire_id"] for q in qnrs}}

    with st.container(border=True):
        st.subheader("Generate & Export Verifiable ESG Reports")
        rc1, rc2, rc3 = st.columns(3)
        company = rc1.text_input("Entity Name (blank = all)", value=active_company or "", placeholder="e.g., Infosys (Public Demo)")
        period = rc2.text_input("Reporting Period (blank = all)", value=active_period or "", placeholder="e.g., FY 2022-23")
        qnr_choice = rc3.selectbox("Include Questionnaire", list(qnr_map.keys()))

        b1, b2 = st.columns([1.4, 2.6])
        if b1.button("Generate Final ESG Report", type="primary", use_container_width=True):
            files = rep_svc.generate_esg_report(
                company=company.strip() or None,
                reporting_period=period.strip() or None,
                questionnaire_id=qnr_map[qnr_choice],
            )
            xlsx_bytes = files.xlsx_path.read_bytes() if files.xlsx_path and files.xlsx_path.exists() else b""
            st.session_state["last_report_files"] = {
                "report_id": files.report_id,
                "md": files.markdown_path.read_text(encoding="utf-8"),
                "html": files.html_path.read_text(encoding="utf-8"),
                "csv": files.csv_path.read_text(encoding="utf-8") if files.csv_path else None,
                "xlsx": xlsx_bytes,
            }
            st.success(files.summary)
        b2.caption("Exports Markdown, printable HTML (use browser Print -> Save as PDF), multi-sheet Excel (.xlsx), and formula-safe CSV.")

        rep_bundle = st.session_state.get("last_report_files")
        if rep_bundle:
            dc1, dc2, dc3, dc4 = st.columns(4)
            dc1.download_button(
                "Download Markdown (.md)",
                data=rep_bundle["md"].encode("utf-8"),
                file_name=f"{rep_bundle['report_id']}_esg_report.md",
                mime="text/markdown",
                use_container_width=True,
            )
            dc2.download_button(
                "Download Printable HTML",
                data=rep_bundle["html"].encode("utf-8"),
                file_name=f"{rep_bundle['report_id']}_esg_report.html",
                mime="text/html",
                use_container_width=True,
            )
            dc3.download_button(
                "Download Audit Workbook (.xlsx)",
                data=rep_bundle["xlsx"],
                file_name=f"{rep_bundle['report_id']}_esg_audit.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )
            if rep_bundle.get("csv"):
                dc4.download_button(
                    "Download Questionnaire (.csv)",
                    data=rep_bundle["csv"].encode("utf-8"),
                    file_name=f"{rep_bundle['report_id']}_questionnaire.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

            with st.expander("Live Report Preview (Before Export)", expanded=False):
                st.markdown(rep_bundle["md"])

    st.divider()
    tab_trace, tab_hist, tab_appr, tab_audit, tab_agents = st.tabs(
        [
            "Evidence-to-Answer Traceability",
            "Report Version History",
            "Reviewer Approvals",
            "Audit Event Stream",
            "Agent Execution History",
        ]
    )

    with tab_trace:
        selected_qid = qnr_map[qnr_choice]
        if not selected_qid and qnrs:
            selected_qid = qnrs[0]["questionnaire_id"]
        if selected_qid:
            q_rows = [r for r in q_svc.get_questionnaire_answers(selected_qid) if r.get("answer_id")]
            if q_rows:
                chosen_q = st.selectbox("Select Answered Question to Trace", [r["question_id"] for r in q_rows])
                row = next(r for r in q_rows if r["question_id"] == chosen_q)
                with st.container(border=True):
                    st.markdown(f"**1. Question (`{row['question_id']}` — {row['category']}):** {row['question_text']}")
                    st.markdown(f"**2. Generated Answer (`{row['answer_status']}`, conf={row['confidence']}):** {row['answer_text']}")
                    ev_ids = json.loads(row.get("evidence_ids_json") or "[]")
                    st.markdown(f"**3. Supporting Evidence Lineage ({len(ev_ids)} record(s)):**")
                    for eid in ev_ids:
                        ev = ev_svc.get_evidence_view(eid)
                        if ev:
                            st.caption(f"• `{ev.evidence_id}` | {ev.source_reference} | Method: {ev.extraction_method}")
                            st.text(ev.source_text[:280])
                    linked_appr = [a for a in approvals if a["target_id"] == row["answer_id"]]
                    if linked_appr:
                        st.markdown(f"**4. Human Approval:** `{linked_appr[0]['decision']}` by **{linked_appr[0]['reviewer_name']}** at `{linked_appr[0]['created_at']}` — {linked_appr[0]['rationale']}")
                    else:
                        st.caption("4. Human Approval: Pending reviewer sign-off.")
            else:
                st.info("Process a questionnaire to inspect evidence-to-answer traceability.")
        else:
            st.info("No questionnaires loaded yet.")

    with tab_hist:
        rep_hist = rep_svc.list_generated_reports(company=active_company)
        if rep_hist:
            st.dataframe(
                [
                    {
                        "Version": h["version"],
                        "Report ID": h["report_id"],
                        "Entity": h["company"],
                        "Period": h["reporting_period"],
                        "Generated At": h["generated_at"],
                        "Actor": h["actor"],
                        "Summary": h["summary"],
                    }
                    for h in rep_hist
                ],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No reports generated yet. Click 'Generate Final ESG Report' above.")

    with tab_appr:
        if approvals:
            st.dataframe(
                [
                    {
                        "Approval ID": a["approval_id"],
                        "Target": f"{a['target_type']}:{a['target_id']}",
                        "Decision": a["decision"],
                        "Reviewer": a["reviewer_name"],
                        "Rationale": a["rationale"],
                        "Timestamp": a["created_at"],
                    }
                    for a in approvals
                ],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No human approvals recorded yet.")

    with tab_audit:
        events = wf_svc.list_audit_events(limit=200)
        if events:
            paged_ev, _, _ = paginate_items(events, 20, "audit_ev")
            st.dataframe(
                [
                    {
                        "Timestamp": e["created_at"],
                        "Event Type": e["event_type"],
                        "Actor": e["actor"],
                        "Entity": f"{e.get('entity_type') or '-'}:{e.get('entity_id') or '-'}",
                        "Summary": e["summary"],
                    }
                    for e in paged_ev
                ],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No audit events logged yet.")

    with tab_agents:
        runs = wf_svc.get_agent_runs()
        if runs:
            paged_runs, _, _ = paginate_items(runs, 20, "agent_hist")
            st.dataframe(
                [
                    {
                        "Workflow": r["workflow_run_id"],
                        "Agent": r["agent_id"],
                        "Status": r["status"],
                        "Duration (ms)": r.get("duration_ms") or 0.0,
                        "Retries": r.get("retry_count") or 0,
                        "Output": (r.get("output_reference") or "-")[:90],
                        "Error": r.get("error_message") or "-",
                    }
                    for r in paged_runs
                ],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No agent execution history logged yet.")

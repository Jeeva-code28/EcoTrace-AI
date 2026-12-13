"""Page 7: Audit & Reporting — end-to-end lineage, report generation, change history & exports."""

from __future__ import annotations

import json
import streamlit as st

from core.config import Settings
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import paginate_items, render_empty_state, render_page_header
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from services.evidence_service import EvidenceService
from services.questionnaire_service import QuestionnaireService
from services.report_service import ReportService
from services.workflow_service import WorkflowService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Audit Lineage & Verifiable Reporting",
        "Generate evidence-backed ESG reports and inspect full traceability from question to workflow, source, calculation, verification, and human approval.",
        tag="AUDIT TRAIL & EXPORTS",
    )

    rep_svc = ReportService(settings, db, repo)
    wf_svc = WorkflowService(settings, db, repo)
    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=False)
    ev_svc = EvidenceService(repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Reports export strictly from the chosen entity/period and save cleanly under reports/<entity>/<period>/.")

    qnrs = repo.list_questionnaires(company=active_company)
    approvals = repo.list_approvals(company=active_company, limit=200)
    with db.transaction() as conn:
        calcs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM calculations WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?)) ORDER BY created_at DESC LIMIT 100;",
                (active_company, active_company),
            ).fetchall()
        ]
    qnr_map = {"None": None, **{f"{q['name']} ({q['questionnaire_id']})": q["questionnaire_id"] for q in qnrs}}

    with st.container(border=True):
        st.subheader("Generate & Export Verifiable ESG Reports")
        rc1, rc2, rc3 = st.columns(3)
        company = rc1.text_input("Company (blank = all)", value=active_company or "", placeholder="e.g., Infosys (Public Demo)")
        period = rc2.text_input("Reporting Period (blank = all)", value=active_period or "", placeholder="e.g., FY 2022-23")
        qnr_choice = rc3.selectbox("Include Questionnaire", list(qnr_map.keys()))

        rc4, rc5 = st.columns(2)
        framework_choice = rc4.selectbox("Framework", ["BRSR", "BRSR + GHG Protocol Inventory"])
        approval_choice = rc5.selectbox(
            "Approval Status Scope",
            ["All Processed Disclosures", "Verified & Human-Approved Only"],
        )
        approval_scope = "VERIFIED_ONLY" if approval_choice.startswith("Verified") else "ALL"

        b1, b2 = st.columns([1.4, 2.6])
        if b1.button("Generate Final ESG Report", type="primary", use_container_width=True):
            files = rep_svc.generate_esg_report(
                company=company.strip() or None,
                reporting_period=period.strip() or None,
                questionnaire_id=qnr_map[qnr_choice],
                framework=framework_choice,
                approval_scope=approval_scope,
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
        b2.caption("Exports CSV, multi-sheet Excel (.xlsx), Markdown (.md), and printable HTML (open HTML -> Browser Print -> Save as PDF cleanly with zero heavy binaries).")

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
            "End-to-End Traceability Lineage",
            "Report Version History",
            "Approvals & Change History",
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
                approvals_by_target = {a["target_id"]: a for a in approvals}
                calc_summary = (
                    f"{calcs[0]['calculation_id']} ({calcs[0]['scope']}: {calcs[0].get('output_tco2e') or 'N/A'} tCO2e)"
                    if calcs
                    else "None logged"
                )
                lineage_rows = []
                for r in q_rows[:200]:
                    appr = approvals_by_target.get(r["answer_id"])
                    ev_ids = json.loads(r.get("evidence_ids_json") or "[]")
                    lineage_rows.append(
                        {
                            "Timestamp": r.get("answer_updated_at") or "-",
                            "Workflow ID": r.get("workflow_run_id") or "Ad-hoc RAG",
                            "Question ID": r["question_id"],
                            "Agent ID": "rag / verification" if r.get("workflow_run_id") else "questionnaire_service",
                            "Source Evidence": r.get("source_reference") or (f"{len(ev_ids)} IDs" if ev_ids else "ABSTAINED"),
                            "Calculation Record": calc_summary if r.get("is_calculated") else "N/A (Direct Disclosure)",
                            "Reviewer": appr["reviewer_name"] if appr else "-",
                            "Approval Status": r.get("answer_status") or "-",
                            "Change History": (
                                f"{json.loads(appr['previous_state_json']).get('status', '?')} -> {json.loads(appr['new_state_json']).get('status', '?')}"
                                if appr
                                else "Initial automated draft"
                            ),
                        }
                    )
                paged_lin, _, _ = paginate_items(lineage_rows, 15, "lineage_tbl")
                st.dataframe(paged_lin, use_container_width=True, hide_index=True)

                chosen_q = st.selectbox("Drill Down Into Complete Question Lineage", [r["question_id"] for r in q_rows])
                row = next(r for r in q_rows if r["question_id"] == chosen_q)
                with st.container(border=True):
                    st.markdown(f"**1. Question (`{row['question_id']}` — {row['category']}):** {row['question_text']}")
                    st.markdown(f"**2. Workflow & Verification (`{row.get('workflow_run_id') or 'Direct RAG'}`):** `{row['answer_status']}` (`conf={row['confidence']}`) — {row['answer_text']}")
                    ev_ids = json.loads(row.get("evidence_ids_json") or "[]")
                    st.markdown(f"**3. Supporting Source Evidence ({len(ev_ids)} record(s)):**")
                    for eid in ev_ids:
                        ev = ev_svc.get_evidence_view(eid)
                        if ev:
                            st.caption(f"• `{ev.evidence_id}` | {ev.source_reference} | Method: {ev.extraction_method}")
                            st.text(ev.source_text[:280])
                    linked_appr = [a for a in approvals if a["target_id"] == row["answer_id"]]
                    if linked_appr:
                        st.markdown(
                            f"**4. Human Approval & Change History:** `{linked_appr[0]['decision']}` by **{linked_appr[0]['reviewer_name']}** "
                            f"at `{linked_appr[0]['created_at']}` — {linked_appr[0]['rationale']}"
                        )
                    else:
                        st.caption("4. Human Approval: Pending reviewer sign-off.")
            else:
                render_empty_state(
                    "No Answered Questions to Trace",
                    "Run Questionnaire Auto-Fill on Page 3 or execute the 12-agent workflow on Page 4.",
                )
        else:
            render_empty_state(
                "No Questionnaires Loaded",
                "Import a questionnaire on Page 3 or load the public demo dataset on Page 1.",
            )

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
                        "Decision": json.loads(a.get("new_state_json") or "{}").get("action") or a["decision"],
                        "Reviewer": a["reviewer_name"],
                        "Previous State": a.get("previous_state_json") or "{}",
                        "New State": a.get("new_state_json") or "{}",
                        "Comments": a["rationale"],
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
        events = wf_svc.list_audit_events(limit=200, company=active_company)
        if events:
            paged_ev, _, _ = paginate_items(events, 20, "audit_ev")
            st.dataframe(
                [
                    {
                        "Timestamp": e["created_at"],
                        "Workflow ID": e.get("workflow_run_id") or "-",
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
        runs = wf_svc.get_agent_runs(company=active_company)
        if runs:
            paged_runs, _, _ = paginate_items(runs, 20, "agent_hist")
            st.dataframe(
                [
                    {
                        "Workflow ID": r["workflow_run_id"],
                        "Agent ID": r["agent_id"],
                        "Status": r["status"],
                        "Started": r.get("started_at") or "-",
                        "Ended": r.get("ended_at") or "-",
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
            st.info("No agent executions logged yet.")

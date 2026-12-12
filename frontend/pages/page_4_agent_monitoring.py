"""Page 4: Agent Monitoring — visual 12-agent workflow graph, execution telemetry, and checkpoint recovery."""

from __future__ import annotations

import json
import altair as alt
import pandas as pd
import streamlit as st

from core.config import Settings
from core.security import escape_html
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import render_kpi_card, render_page_header
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from frontend.styles.theme import PALETTE
from services.workflow_service import WorkflowService


def _render_visual_workflow_graph(runs: list[dict], registered: list[dict]) -> None:
    """Render a live status-colored 12-agent pipeline graph."""
    latest_by_agent = {}
    for r in runs:
        latest_by_agent[r["agent_id"]] = r

    nodes_html = []
    for idx, ag in enumerate(registered, start=1):
        aid = ag["agent_id"]
        run = latest_by_agent.get(aid)
        status = run["status"] if run else "IDLE"
        dur = f"{run.get('duration_ms') or 0:.1f} ms" if run else "-"
        if status == "COMPLETED":
            border = PALETTE["forest"]
            bg = "#ECF7F0"
        elif status == "FAILED":
            border = "#DC2626"
            bg = "#FEE2E2"
        elif status == "SKIPPED":
            border = "#94A3B8"
            bg = "#F8FAFC"
        else:
            border = PALETTE["border"]
            bg = "#FFFFFF"
        nodes_html.append(
            f"<div class='eco-dag-node' style='border-left:4px solid {border};background:{bg};'>"
            f"<div style='font-weight:700;color:#142542;'>{idx}. {escape_html(ag['name'])}</div>"
            f"<div style='font-size:0.74rem;color:#334155;margin-top:0.2rem;'>"
            f"Status: <strong>{escape_html(status)}</strong> · {escape_html(dur)}</div>"
            f"</div>"
        )
    st.markdown(f"<div class='eco-dag-grid'>{''.join(nodes_html)}</div>", unsafe_allow_html=True)


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "12-Agent Workflow Monitoring & Fault Recovery",
        "Visual execution graph, token/latency telemetry, checkpoint persistence, and controlled failure recovery.",
        tag="12-AGENT DAG ORCHESTRATOR",
    )

    wf_svc = WorkflowService(settings, db, repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Workflow runs execute against the selected entity filter below.")
    all_workflows = wf_svc.list_workflows(limit=50)
    workflows = (
        [w for w in all_workflows if (w.get("company") or "").strip().lower() == active_company.lower()]
        if active_company
        else all_workflows
    )
    reg_agents = wf_svc.list_registered_agents()

    # Global Workflow Reliability Metrics
    total_wf = len(workflows)
    completed_wf = sum(1 for w in workflows if w["status"] == "COMPLETED")
    failed_wf = sum(1 for w in workflows if w["status"] == "FAILED")
    success_rate = f"{round((completed_wf / total_wf) * 100, 1)}%" if total_wf else "N/A"
    all_runs = wf_svc.get_agent_runs()
    total_tokens = sum(int(r["token_usage"]) for r in all_runs if r.get("token_usage") is not None)
    known_costs = [float(r["estimated_cost_usd"]) for r in all_runs if r.get("estimated_cost_usd") is not None]
    cost_display = f"${sum(known_costs):.4f}" if known_costs else "N/A (Local/Free Tier)"

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_card("Workflow Runs", total_wf, f"{completed_wf} completed · {failed_wf} failed")
    with k2:
        render_kpi_card("Workflow Success Rate", success_rate)
    with k3:
        render_kpi_card("Logged LLM Tokens", total_tokens if total_tokens else "0 (Local Mode)")
    with k4:
        render_kpi_card("Tracked API Cost", cost_display)

    with db.transaction() as conn:
        qnrs = [dict(r) for r in conn.execute("SELECT questionnaire_id, name FROM questionnaires ORDER BY created_at DESC;").fetchall()]
    qnr_map = {"None (Documents & Compliance Only)": None, **{f"{q['name']} ({q['questionnaire_id']})": q["questionnaire_id"] for q in qnrs}}

    with st.container(border=True):
        st.subheader("Execute 12-Agent Workflow")
        with st.form("run_workflow_form"):
            objective = st.text_input(
                "ESG Objective",
                value="Evaluate corporate ESG disclosures, compute emissions, verify BRSR compliance, and detect conflicts.",
            )
            c1, c2, c3, c4 = st.columns(4)
            company = c1.text_input("Company Filter (optional)", value=active_company or "")
            rep_year = c2.text_input("Reporting Year (optional)", value=active_period or "")
            qnr_choice = c3.selectbox("Questionnaire", list(qnr_map.keys()))
            max_q = c4.number_input("Max Questions in RAG (0 = All)", min_value=0, max_value=500, value=25, step=25)

            enable_sem = st.checkbox("Enable FastEmbed Semantic Search", value=True)
            fault_agent = None
            retries = 1
            if settings.fault_injection_allowed:
                with st.expander("Developer Fault-Injection Recovery Demo Controls"):
                    fc1, fc2 = st.columns(2)
                    fault_choice = fc1.selectbox(
                        "[DEV] Inject Controlled Transient Failure",
                        ["None (Normal Execution)", "calculation", "compliance", "verification"],
                    )
                    auto_retry = fc2.checkbox(
                        "Auto-Retry Once (uncheck to halt and test manual checkpoint resume)",
                        value=True,
                    )
                    fault_agent = None if fault_choice.startswith("None") else fault_choice
                    retries = 1 if auto_retry else 0

            if st.form_submit_button("Execute 12-Agent Workflow", type="primary"):
                with st.spinner("Running 12-agent workflow..."):
                    out = wf_svc.run_workflow(
                        objective=objective,
                        company=company.strip() or None,
                        reporting_year=rep_year.strip() or None,
                        questionnaire_id=qnr_map[qnr_choice],
                        enable_semantic=enable_sem,
                        max_questions=None if max_q == 0 else int(max_q),
                        max_retries_per_agent=retries,
                        fault_injection_agent=fault_agent,
                    )
                if out.final_status == "COMPLETED":
                    st.success(out.summary)
                else:
                    st.error(f"{out.summary} — Use Checkpoint Recovery below.")
                st.rerun()

    if workflows:
        selected_wf_id = st.selectbox(
            "Select Workflow Run to Inspect",
            [w["workflow_run_id"] for w in workflows],
            format_func=lambda wid: next((f"{w['workflow_run_id']} [{w['status']}] — {w['objective'][:55]}" for w in workflows if w["workflow_run_id"] == wid), wid),
        )
        wf_detail = next(w for w in workflows if w["workflow_run_id"] == selected_wf_id)
        runs = wf_svc.get_agent_runs(selected_wf_id)

        st.subheader("Live 12-Agent Pipeline Graph")
        _render_visual_workflow_graph(runs, reg_agents)

        if wf_detail["status"] == "FAILED":
            st.error(f"Halted at checkpoint `{wf_detail.get('last_completed_agent')}`: `{wf_detail.get('error_message')}`")
            if st.button("Resume From Last Saved Checkpoint", type="primary"):
                with st.spinner("Resuming workflow from checkpoint..."):
                    res_out = wf_svc.resume_workflow(
                        selected_wf_id,
                        questionnaire_id=qnr_map[qnr_choice],
                        enable_semantic=True,
                        max_questions=None if max_q == 0 else int(max_q),
                    )
                st.success(f"Resumed cleanly -> `{res_out.final_status}`!")
                st.rerun()

        if runs:
            c_tbl, c_chart = st.columns([1.45, 1])
            with c_tbl:
                st.subheader("Execution Trace")
                st.dataframe(
                    [
                        {
                            "Agent": r["agent_id"],
                            "Status": r["status"],
                            "Duration (ms)": r.get("duration_ms") or 0.0,
                            "Retries": r.get("retry_count") or 0,
                            "Tokens": r.get("token_usage") if r.get("token_usage") is not None else "0",
                            "Output": (r.get("output_reference") or "-")[:75],
                            "Error": r.get("error_message") or "-",
                        }
                        for r in runs
                    ],
                    use_container_width=True,
                    hide_index=True,
                )
            with c_chart:
                st.subheader("Agent Duration Breakdown")
                df_dur = pd.DataFrame(
                    [
                        {"Step": f"{i+1}. {r['agent_id']}", "Duration_ms": float(r.get("duration_ms") or 0.0), "Status": r["status"]}
                        for i, r in enumerate(runs)
                    ]
                )
                chart = (
                    alt.Chart(df_dur)
                    .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                    .encode(
                        x=alt.X("Duration_ms:Q", title="Duration (ms)"),
                        y=alt.Y("Step:N", sort=None, title=None),
                        color=alt.Color(
                            "Status:N",
                            scale=alt.Scale(
                                domain=["COMPLETED", "FAILED", "SKIPPED"],
                                range=[PALETTE["forest"], "#DC2626", "#94A3B8"],
                            ),
                        ),
                        tooltip=["Step", "Status", "Duration_ms"],
                    )
                    .properties(height=280)
                )
                st.altair_chart(chart, use_container_width=True)

            with st.expander("Detailed Agent Input / Output & Retry Logs"):
                for r in runs:
                    st.markdown(f"**{r['agent_id']}** (`{r['status']}`, retry={r.get('retry_count') or 0}, {r.get('duration_ms') or 0:.1f} ms)")
                    st.caption(f"Input: {r.get('input_summary') or '-'}")
                    for log_line in json.loads(r.get("logs_json") or "[]"):
                        st.text(f"  • {log_line}")
                    if r.get("error_message"):
                        st.error(r["error_message"])
    else:
        st.info("No workflow runs yet. Execute the 12-agent workflow above.")

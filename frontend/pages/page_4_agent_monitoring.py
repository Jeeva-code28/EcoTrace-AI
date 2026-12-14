"""Page 4: Agent Monitoring — 12-agent execution, dependency graph, checkpoint history & recovery."""

from __future__ import annotations

from datetime import datetime
import json
import re
import altair as alt
import pandas as pd
import streamlit as st

from core.config import Settings
from core.security import escape_html
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import render_empty_state, render_kpi_card, render_page_header, status_badge_html
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from frontend.styles.theme import PALETTE
from services.workflow_service import WorkflowService


def _compute_workflow_duration(started_at: str | None, completed_at: str | None, runs: list[dict]) -> str:
    if started_at and completed_at:
        try:
            t0 = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(completed_at.replace("Z", "+00:00"))
            ms = max(0.0, (t1 - t0).total_seconds() * 1000.0)
            return f"{ms:.1f} ms"
        except ValueError:
            pass
    total_ms = sum(float(r.get("duration_ms") or 0.0) for r in runs)
    return f"{total_ms:.1f} ms" if total_ms else "-"


def _render_visual_workflow_graph(runs: list[dict], registered: list[dict]) -> None:
    """Render a live status-colored 12-agent dependency graph."""
    latest_by_agent = {}
    for r in runs:
        latest_by_agent[r["agent_id"]] = r

    nodes_html = []
    for idx, ag in enumerate(registered, start=1):
        aid = ag["agent_id"]
        deps = json.loads(ag.get("dependencies_json") or "[]")
        dep_txt = ", ".join(deps) if deps else "Root"
        run = latest_by_agent.get(aid)
        status = run["status"] if run else "NOT_RUN"
        dur = f"{run.get('duration_ms') or 0:.1f} ms" if run else "-"
        if status == "COMPLETED":
            border, bg = PALETTE["forest"], "#ECF7F0"
        elif status == "FAILED":
            border, bg = "#DC2626", "#FEE2E2"
        elif status in {"SKIPPED", "RETRYING"}:
            border, bg = "#D97706", "#FEF3C7"
        else:
            border, bg = PALETTE["border"], "#FFFFFF"
        nodes_html.append(
            f"<div class='eco-dag-node' style='border-left:4px solid {border};background:{bg};'>"
            f"<div style='font-weight:700;color:#142542;'>{idx}. {escape_html(ag['name'])}</div>"
            f"<div style='font-size:0.73rem;color:#334155;margin-top:0.18rem;'>"
            f"Status: <strong>{escape_html(status)}</strong> · {escape_html(dur)}</div>"
            f"<div style='font-size:0.68rem;color:#526273;margin-top:0.12rem;'>Depends on: {escape_html(dep_txt)}</div>"
            f"</div>"
        )
    st.markdown(f"<div class='eco-dag-grid'>{''.join(nodes_html)}</div>", unsafe_allow_html=True)


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "12-Agent Workflow Monitoring & Fault Recovery",
        "Genuine execution traces for all 12 registered agents, dependency DAG, checkpoint history, and transient fault recovery.",
        tag="12-AGENT DAG ORCHESTRATOR",
    )

    wf_svc = WorkflowService(settings, db, repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Workflow runs execute against the selected entity filter below.")
    workflows = wf_svc.list_workflows(limit=50, company=active_company)
    reg_agents = wf_svc.list_registered_agents()

    # Global Workflow Reliability Metrics
    total_wf = len(workflows)
    completed_wf = sum(1 for w in workflows if w["status"] == "COMPLETED")
    failed_wf = sum(1 for w in workflows if w["status"] == "FAILED")
    success_rate = f"{round((completed_wf / total_wf) * 100, 1)}%" if total_wf else "NOT EVALUATED"
    scoped_runs = wf_svc.get_agent_runs(company=active_company)
    total_tokens = sum(int(r["token_usage"]) for r in scoped_runs if r.get("token_usage") is not None)
    known_costs = [float(r["estimated_cost_usd"]) for r in scoped_runs if r.get("estimated_cost_usd") is not None]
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

    qnrs = repo.list_questionnaires(company=active_company)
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
                rep_val = rep_year.strip() or None
                year_only = rep_val if (rep_val and re.fullmatch(r"\d{4}", rep_val)) else None
                with st.spinner("Running 12-agent workflow..."):
                    out = wf_svc.run_workflow(
                        objective=objective,
                        company=company.strip() or None,
                        reporting_year=year_only,
                        reporting_period=rep_val,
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

    if not workflows:
        render_empty_state(
            "No Workflow Executions Logged",
            "Click 'Execute 12-Agent Workflow' above to run and monitor all 12 ESG agents.",
        )
        return

    selected_wf_id = st.selectbox(
        "Select Workflow Run to Inspect",
        [w["workflow_run_id"] for w in workflows],
        format_func=lambda wid: next((f"{w['workflow_run_id']} [{w['status']}] — {w['objective'][:55]}" for w in workflows if w["workflow_run_id"] == wid), wid),
    )
    wf_detail = next(w for w in workflows if w["workflow_run_id"] == selected_wf_id)
    runs = wf_svc.get_agent_runs(selected_wf_id)
    wf_events = wf_svc.list_audit_events(workflow_run_id=selected_wf_id, limit=100)

    # Workflow Summary Header Strip
    latest_run_by_agent = {r["agent_id"]: r for r in runs}
    comp_agents = sum(1 for r in latest_run_by_agent.values() if r["status"] == "COMPLETED")
    fail_agents = sum(1 for r in latest_run_by_agent.values() if r["status"] == "FAILED")
    wf_dur = _compute_workflow_duration(wf_detail.get("started_at"), wf_detail.get("completed_at"), runs)

    w1, w2, w3, w4, w5 = st.columns(5)
    with w1:
        render_kpi_card("Workflow ID", wf_detail["workflow_run_id"], f"Started: {wf_detail.get('started_at') or '-'}")
    with w2:
        render_kpi_card("Entity & Period", wf_detail.get("company") or "All Entities", f"Period: {wf_detail.get('reporting_period') or 'All'}")
    with w3:
        render_kpi_card("Workflow Status", wf_detail["status"], f"Duration: {wf_dur}")
    with w4:
        render_kpi_card("Completed Agents", f"{comp_agents} / {len(reg_agents)}", f"Checkpoint: {wf_detail.get('last_completed_agent') or '-'}")
    with w5:
        render_kpi_card("Failed Agents", fail_agents, "See recovery details below" if fail_agents else "Zero agent errors")

    st.subheader("12-Agent Dependency Graph & Live Status")
    _render_visual_workflow_graph(runs, reg_agents)

    if wf_detail["status"] == "FAILED":
        st.error(f"Halted at checkpoint `{wf_detail.get('last_completed_agent')}`: `{wf_detail.get('error_message')}`")
        if st.button("Resume From Last Saved Checkpoint", type="primary"):
            ckpt_saved = json.loads(wf_detail.get("checkpoint_json") or "{}")
            with st.spinner("Resuming workflow from checkpoint..."):
                res_out = wf_svc.resume_workflow(
                    selected_wf_id,
                    questionnaire_id=qnr_map[qnr_choice] or ckpt_saved.get("questionnaire_id"),
                    enable_semantic=enable_sem,
                    max_questions=None if max_q == 0 else int(max_q),
                )
            st.success(f"Resumed cleanly -> `{res_out.final_status}`!")
            st.rerun()

    # Complete 12-Agent Execution Matrix (all 12 agents in order)
    st.subheader("12-Agent Execution Details")
    agent_matrix = []
    for idx, ag in enumerate(reg_agents, start=1):
        r = latest_run_by_agent.get(ag["agent_id"])
        deps = ", ".join(json.loads(ag.get("dependencies_json") or "[]")) or "Root"
        agent_matrix.append(
            {
                "#": idx,
                "Agent": ag["name"],
                "Task & Dependencies": f"{ag['description']} [Deps: {deps}]",
                "Actual Status": r["status"] if r else "NOT_RUN",
                "Input": (r.get("input_summary") or "-")[:60] if r else "-",
                "Output": (r.get("output_reference") or "-")[:65] if r else "-",
                "Start Time": r.get("started_at") or "-" if r else "-",
                "End Time": r.get("ended_at") or "-" if r else "-",
                "Duration (ms)": round(float(r.get("duration_ms") or 0.0), 1) if r else 0.0,
                "Retries": r.get("retry_count") or 0 if r else 0,
                "Tokens": r.get("token_usage") if (r and r.get("token_usage") is not None) else "N/A",
                "Cost": f"${r['estimated_cost_usd']:.4f}" if (r and r.get("estimated_cost_usd") is not None) else "N/A",
                "Errors": r.get("error_message") or "-" if r else "-",
            }
        )
    st.dataframe(agent_matrix, width="stretch", hide_index=True)

    c_chart, c_ckpt = st.columns([1.25, 1])
    with c_chart:
        st.subheader("Workflow Execution Timeline")
        if runs:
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
                .properties(height=270)
            )
            st.altair_chart(chart, width="stretch")
    with c_ckpt:
        st.subheader("Checkpoint & Recovery History")
        ckpt = json.loads(wf_detail.get("checkpoint_json") or "{}")
        st.markdown(status_badge_html(wf_detail["status"]), unsafe_allow_html=True)
        st.caption(f"Last Completed Checkpoint Agent: `{wf_detail.get('last_completed_agent') or 'None'}`")
        if ckpt:
            st.json(ckpt, expanded=False)
        else:
            st.caption("No checkpoint snapshot stored yet.")
        if wf_events:
            st.dataframe(
                [
                    {"Time": ev["created_at"], "Event": ev["event_type"], "Actor": ev["actor"], "Summary": ev["summary"][:75]}
                    for ev in wf_events[:12]
                ],
                width="stretch",
                hide_index=True,
            )

    if runs:
        with st.expander("Expandable Agent Execution & Retry Logs"):
            for r in runs:
                st.markdown(
                    f"**{r['agent_id']}** (`{r['status']}`, retry={r.get('retry_count') or 0}, "
                    f"{r.get('duration_ms') or 0:.1f} ms) · `{r.get('started_at') or '-'}` → `{r.get('ended_at') or '-'}`"
                )
                st.caption(f"Input: {r.get('input_summary') or '-'} | Output: {r.get('output_reference') or '-'}")
                for log_line in json.loads(r.get("logs_json") or "[]"):
                    st.text(f"  • {log_line}")
                if r.get("error_message"):
                    st.error(r["error_message"])

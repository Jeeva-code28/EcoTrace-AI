"""Page 1: Executive Dashboard — enterprise ESG overview, E/S/G pillars, agent telemetry & queues."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
import altair as alt
import pandas as pd
import streamlit as st

from core.config import Settings
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import (
    render_empty_state,
    render_kpi_card,
    render_page_header,
    render_workflow_stepper,
    status_badge_html,
)
from frontend.components.workspace_context import (
    get_active_workspace,
    render_workspace_scope_banner,
    set_active_workspace,
)
from frontend.styles.theme import PALETTE
from services.benchmark_service import BenchmarkService
from services.demo_loader import load_public_demo_dataset
from services.report_service import ReportService
from services.workflow_service import WorkflowService


def _go_to_page(page_label: str) -> None:
    st.session_state["nav_page"] = page_label


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Executive ESG Intelligence Dashboard",
        "Real-time sustainability telemetry, verified evidence coverage, E/S/G pillar summaries, and governance queues.",
        tag="ECOTRACE INTELLIGENCE",
    )

    bench = BenchmarkService(settings, db, repo)
    wf_svc = WorkflowService(settings, db, repo)
    active_company, active_period = get_active_workspace()

    with db.transaction() as conn:
        docs = repo.list_documents(company=active_company, reporting_period=active_period)
        ev_filtered = repo.list_evidence(limit=5000, company=active_company, reporting_period=active_period)
        calcs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM calculations WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?));",
                (active_company, active_company),
            ).fetchall()
        ]
        conflicts_all = [
            dict(r)
            for r in conn.execute(
                """
                SELECT c.*
                FROM conflicts c
                LEFT JOIN evidence e ON e.evidence_id = c.evidence_a_id
                WHERE (? IS NULL OR LOWER(COALESCE(e.company, '')) = LOWER(?));
                """,
                (active_company, active_company),
            ).fetchall()
        ]
        comp_all = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM compliance_results WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?));",
                (active_company, active_company),
            ).fetchall()
        ]
        scoped_qnrs = repo.list_questionnaires(company=active_company)
        qids_scope = [q["questionnaire_id"] for q in scoped_qnrs]
        if active_company and not qids_scope:
            latest_answers = []
        elif qids_scope:
            ph = ",".join("?" for _ in qids_scope)
            latest_answers = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT q.question_id, q.category, a.status, a.confidence
                    FROM questions q
                    LEFT JOIN answers a ON a.answer_id = (
                        SELECT a2.answer_id FROM answers a2
                        WHERE a2.question_pk = q.id ORDER BY a2.rowid DESC LIMIT 1
                    )
                    WHERE q.questionnaire_id IN ({ph});
                    """,
                    qids_scope,
                ).fetchall()
            ]
        else:
            latest_answers = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT q.question_id, q.category, a.status, a.confidence
                    FROM questions q
                    LEFT JOIN answers a ON a.answer_id = (
                        SELECT a2.answer_id FROM answers a2
                        WHERE a2.question_pk = q.id ORDER BY a2.rowid DESC LIMIT 1
                    );
                    """
                ).fetchall()
            ]

    approvals_cnt = len(repo.list_approvals(company=active_company, limit=500))
    reports_cnt = len(ReportService(settings, db, repo).list_generated_reports(limit=200, company=active_company))

    workflows = wf_svc.list_workflows(limit=25, company=active_company)
    scoped_agent_runs = wf_svc.get_agent_runs(company=active_company)

    latest_qid = scoped_qnrs[0]["questionnaire_id"] if scoped_qnrs else None
    eval_summary = bench.evaluate_ground_truth(questionnaire_id=latest_qid, company=active_company)

    open_conflicts = [c for c in conflicts_all if c["status"] == "OPEN"]
    needs_review_q = [a for a in latest_answers if a.get("status") == "NEEDS_REVIEW"]
    verified_q = [a for a in latest_answers if a.get("status") == "VERIFIED"]
    failed_runs = [r for r in scoped_agent_runs if r.get("status") == "FAILED"]
    doc_warnings = [d for d in docs if d.get("extraction_status") in {"PARTIAL_WITH_WARNINGS", "EMPTY_OR_UNREADABLE", "FAILED"}]

    # Assessment status computed honestly from live DB state
    if not docs and not latest_answers:
        assessment_status = "EMPTY"
    elif open_conflicts or failed_runs or any(c.get("classification") == "POTENTIAL_NON_COMPLIANCE" for c in comp_all):
        assessment_status = "ACTION_REQUIRED"
    elif needs_review_q or not comp_all:
        assessment_status = "IN_PROGRESS"
    else:
        assessment_status = "READY_FOR_EXPORT"

    # Workflow Stepper: UPLOAD -> EXTRACT -> ANALYSE -> VERIFY -> REVIEW -> APPROVE -> EXPORT
    render_workflow_stepper(
        [
            ("UPLOAD", len(docs) > 0, f"{len(docs)} file(s)"),
            ("EXTRACT", len(ev_filtered) > 0, f"{len(ev_filtered)} records"),
            ("ANALYSE", eval_summary.answered_count > 0 or len(calcs) > 0, f"{eval_summary.answered_count} answered"),
            ("VERIFY", eval_summary.validation_pass_rate_pct is not None or len(comp_all) > 0, f"{eval_summary.validation_pass_rate_pct or 0}% cit."),
            ("REVIEW", len(docs) > 0 and (approvals_cnt > 0 or (len(open_conflicts) == 0 and eval_summary.answered_count > 0)), f"{len(open_conflicts)} conflicts"),
            ("APPROVE", approvals_cnt > 0 or len(verified_q) > 0, f"{approvals_cnt} sign-offs"),
            ("EXPORT", reports_cnt > 0, f"{reports_cnt} report(s)"),
        ]
    )

    render_workspace_scope_banner(
        f"Framework: BRSR (Extensible) · Assessment Status: {assessment_status}"
    )

    # Top Action Strip + Context Bar
    p1_flash = st.session_state.pop("p1_flash_msg", None)
    if p1_flash:
        st.success(p1_flash)
    ac1, ac2, ac3, ac4, ac5, ac6 = st.columns([1.4, 1, 1, 1, 1, 1.4])
    with ac1:
        if st.button("Load Public Demo Dataset", type="primary", width="stretch"):
            with st.spinner("Ingesting public demo documents & 500-question benchmark..."):
                res = load_public_demo_dataset(settings, db, repo)
            set_active_workspace("Infosys (Public Demo)", "FY 2022-23")
            st.session_state["p1_flash_msg"] = (
                f"Loaded {res['ingested_docs']} new doc(s) ({res['skipped_duplicates']} already present), "
                f"{res['evidence_added']} evidence record(s), {res['questionnaire_questions']} questions."
            )
            st.rerun()
    ac2.button("Upload Docs", on_click=_go_to_page, args=("📄  Document Intelligence",), width="stretch")
    ac3.button("Questionnaire", on_click=_go_to_page, args=("📋  Questionnaire Intelligence",), width="stretch")
    ac4.button("Run 12 Agents", on_click=_go_to_page, args=("🤖  Agent Monitoring",), width="stretch")
    ac5.button("Conflicts & BRSR", on_click=_go_to_page, args=("⚖️  Compliance & Conflicts",), width="stretch")
    ac6.button("Audit & Export", on_click=_go_to_page, args=("📑  Audit & Reporting",), width="stretch")

    # Row 1: Assessment Header & Core Metrics
    total_tco2e = sum(
        (Decimal(str(c["output_tco2e"])) for c in calcs if c.get("status") == "CALCULATED" and c.get("output_tco2e") is not None),
        Decimal("0"),
    )
    wf_success_rate = (
        f"{round((sum(1 for w in workflows if w['status'] == 'COMPLETED') / len(workflows)) * 100.0, 1)}%"
        if workflows
        else "NOT EVALUATED"
    )
    completion_pct = (
        round((eval_summary.answered_count / eval_summary.total_questions) * 100.0, 1)
        if eval_summary.total_questions > 0
        else 0.0
    )

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    with k1:
        render_kpi_card("Entity & Period", active_company or "All Entities", f"Period: {active_period or 'All'}", PALETTE["navy"])
    with k2:
        render_kpi_card("Documents Indexed", len(docs), f"{sum(1 for d in docs if d['extraction_status']=='EXTRACTED')} clean extracts", PALETTE["navy"])
    with k3:
        render_kpi_card("Evidence Records", len(ev_filtered), "Traceable page/cell records", PALETTE["forest"])
    with k4:
        render_kpi_card("Questionnaire", f"{eval_summary.answered_count}/{eval_summary.total_questions}", f"{completion_pct}% evidence-backed", PALETTE["forest"])
    with k5:
        render_kpi_card("Open Conflicts", len(open_conflicts), f"{len(needs_review_q)} answers pending review", "#D97706" if (open_conflicts or needs_review_q) else PALETTE["forest"])
    with k6:
        render_kpi_card("Agent Success Rate", wf_success_rate, f"{len(workflows)} workflow run(s)", PALETTE["navy"])

    # Row 2: Honest Evaluation & Emissions Telemetry
    m1, m2, m3, m4, m5 = st.columns(5)
    with m1:
        render_kpi_card("Evidence Coverage", f"{eval_summary.evidence_coverage_pct}%" if eval_summary.evidence_coverage_pct is not None else "NOT EVALUATED", "Answered items citing DB IDs")
    with m2:
        render_kpi_card("Validation Pass Rate", f"{eval_summary.validation_pass_rate_pct}%" if eval_summary.validation_pass_rate_pct is not None else "NOT EVALUATED", "Verified citations in SQLite")
    with m3:
        if len(ev_filtered) > 0 and eval_summary.extraction_accuracy_pct is not None:
            val, cap = f"{eval_summary.extraction_accuracy_pct}%", f"Pilot sample only (N={eval_summary.extraction_sample_size})"
        else:
            val, cap = "NOT EVALUATED", "No verified extraction ground truth"
        render_kpi_card("Extraction Accuracy", val, cap)
    with m4:
        if eval_summary.answered_count > 0 and eval_summary.questionnaire_accuracy_pct is not None:
            val, cap = f"{eval_summary.questionnaire_accuracy_pct}%", f"Pilot sample only (N={eval_summary.benchmark_sample_size})"
        else:
            val, cap = "NOT EVALUATED", "Run questionnaire on demo set"
        render_kpi_card("Questionnaire Accuracy", val, cap)
    with m5:
        render_kpi_card("Calculated Emissions", f"{total_tco2e:,.2f} tCO2e", f"{sum(1 for c in calcs if c['status']=='CALCULATED')} verified run(s)")

    # Row 2b: Phase 8 Honest Quality & Validation Telemetry
    with st.expander("Quality & Validation Telemetry (Live SQLite Metrics)", expanded=True):
        v1, v2, v3, v4, v5 = st.columns(5)
        with v1:
            render_kpi_card(
                "Questions Mapped",
                f"{eval_summary.mapped_count}/{eval_summary.total_questions}",
                "Canonical ESG metric mapped",
                PALETTE["navy"],
            )
        with v2:
            render_kpi_card(
                "Verified / Total Qs",
                f"{eval_summary.verified_count}/{eval_summary.total_questions}",
                f"Unsupported/abstained: {eval_summary.unsupported_count}",
                PALETTE["forest"],
            )
        with v3:
            fp_val = f"{eval_summary.false_positive_conflict_rate_pct}%" if eval_summary.false_positive_conflict_rate_pct is not None else "NOT EVALUATED"
            render_kpi_card(
                "False-Positive Conflicts",
                fp_val,
                f"Across {eval_summary.total_conflicts} flagged conflict(s)",
                "#D97706" if (eval_summary.false_positive_conflict_rate_pct or 0) > 0 else PALETTE["forest"],
            )
        with v4:
            cv_val = f"{eval_summary.calculation_validation_rate_pct}%" if eval_summary.calculation_validation_rate_pct is not None else "NOT EVALUATED"
            render_kpi_card(
                "Calculation Validation",
                cv_val,
                f"{eval_summary.total_calculations} Decimal run(s) checked",
                PALETTE["forest"],
            )
        with v5:
            ag_val = f"{eval_summary.agent_success_rate_pct}%" if eval_summary.agent_success_rate_pct is not None else "NOT EVALUATED"
            render_kpi_card(
                "Agent Execution Rate",
                ag_val,
                f"{eval_summary.agent_runs_executed} non-skipped agent run(s)",
                PALETTE["navy"],
            )

    # Row 3: Environmental, Social & Governance Pillar Summaries (Live SQLite counts)
    ev_by_cat = Counter((e.get("metric_category") or "General ESG") for e in ev_filtered)
    q_by_cat = Counter((q.get("category") or "General ESG") for q in latest_answers)
    ans_by_cat = Counter(
        (q.get("category") or "General ESG")
        for q in latest_answers
        if q.get("status") not in (None, "INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE")
    )
    ver_by_cat = Counter((q.get("category") or "General ESG") for q in latest_answers if q.get("status") == "VERIFIED")

    p1, p2, p3 = st.columns(3)
    for col, pillar, accent in (
        (p1, "Environmental", PALETTE["forest"]),
        (p2, "Social", PALETTE["navy"]),
        (p3, "Governance", "#2563EB"),
    ):
        with col:
            render_kpi_card(
                f"{pillar} Pillar",
                f"{ev_by_cat.get(pillar, 0)} evidence",
                f"Questions: {ans_by_cat.get(pillar, 0)}/{q_by_cat.get(pillar, 0)} answered · {ver_by_cat.get(pillar, 0)} verified",
                accent,
            )

    # Row 4: Interactive Charts from REAL SQLite data
    ch1, ch2 = st.columns(2)
    with ch1:
        with st.container(border=True):
            st.subheader("GHG Emissions by Scope (Calculated)")
            scope_map: dict[str, float] = {"Scope 1": 0.0, "Scope 2": 0.0, "Scope 3": 0.0}
            for c in calcs:
                if c.get("status") == "CALCULATED" and c.get("output_tco2e") is not None and c["scope"] in scope_map:
                    scope_map[c["scope"]] += float(c["output_tco2e"])
            if any(v > 0 for v in scope_map.values()):
                df_scope = pd.DataFrame([{"Scope": k, "tCO2e": v} for k, v in scope_map.items()])
                chart = (
                    alt.Chart(df_scope)
                    .mark_bar(cornerRadiusTopRight=6, cornerRadiusBottomRight=6)
                    .encode(
                        x=alt.X("tCO2e:Q", title="Emissions (tCO2e)"),
                        y=alt.Y("Scope:N", sort=["Scope 1", "Scope 2", "Scope 3"], title=None),
                        color=alt.Color(
                            "Scope:N",
                            scale=alt.Scale(
                                domain=["Scope 1", "Scope 2", "Scope 3"],
                                range=[PALETTE["navy"], PALETTE["forest"], "#3B82F6"],
                            ),
                            legend=None,
                        ),
                        tooltip=["Scope", alt.Tooltip("tCO2e:Q", format=",.2f")],
                    )
                    .properties(height=220)
                )
                st.altair_chart(chart, width="stretch")
            else:
                render_empty_state(
                    "No Emissions Calculated Yet",
                    "Run deterministic Scope 1, 2, or 3 calculations in ESG Calculation Centre or execute the 12-agent workflow.",
                )

    with ch2:
        with st.container(border=True):
            st.subheader("Questionnaire Coverage by ESG Pillar")
            if latest_answers:
                rows_cat = [{"Category": a["category"], "Status": a.get("status") or "NOT_PROCESSED"} for a in latest_answers]
                df_q = pd.DataFrame(rows_cat).groupby(["Category", "Status"]).size().reset_index(name="Count")
                chart_q = (
                    alt.Chart(df_q)
                    .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
                    .encode(
                        x=alt.X("Category:N", title=None),
                        y=alt.Y("Count:Q", title="Questions"),
                        color=alt.Color(
                            "Status:N",
                            scale=alt.Scale(
                                domain=["VERIFIED", "CALCULATED", "NEEDS_REVIEW", "INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE", "CONFLICT_DETECTED", "NOT_PROCESSED"],
                                range=[PALETTE["forest"], "#0EA5E9", "#F59E0B", "#94A3B8", "#EF4444", "#DC2626", "#CBD5E1"],
                            ),
                        ),
                        tooltip=["Category", "Status", "Count"],
                    )
                    .properties(height=220)
                )
                st.altair_chart(chart_q, width="stretch")
            else:
                render_empty_state(
                    "No Questionnaire Imported Yet",
                    "Import the 500-row CSV/XLSX in Questionnaire Intelligence or click Load Public Demo Dataset.",
                )

    # Row 5: Recent Workflows + Pending Approvals + Recent Errors
    r1, r2 = st.columns(2)
    with r1:
        with st.container(border=True):
            st.subheader("Recent Multi-Agent Workflows")
            if workflows:
                st.dataframe(
                    [
                        {
                            "Run ID": w["workflow_run_id"],
                            "Company": w.get("company") or "All",
                            "Status": w["status"],
                            "Checkpoint": w.get("last_completed_agent") or "-",
                            "Started": w["started_at"],
                        }
                        for w in workflows[:6]
                    ],
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.caption("No workflow executions logged yet for this workspace.")

            comp_counts = Counter(c["classification"] for c in comp_all)
            if comp_counts:
                st.markdown(
                    f"**BRSR Compliance:** {comp_counts.get('DISCLOSED', 0)} Disclosed · "
                    f"{comp_counts.get('MISSING_DISCLOSURE', 0)} Missing · "
                    f"{comp_counts.get('POTENTIAL_NON_COMPLIANCE', 0)} Potential Non-Compliance · "
                    f"{comp_counts.get('NEEDS_HUMAN_REVIEW', 0)} Needs Review"
                )

    with r2:
        with st.container(border=True):
            st.subheader("Pending Approvals & Recent Errors")
            st.markdown(status_badge_html(assessment_status), unsafe_allow_html=True)
            if open_conflicts or needs_review_q:
                st.warning(
                    f"**Pending Human Review:** {len(open_conflicts)} open conflict(s) and "
                    f"{len(needs_review_q)} grounded draft answer(s) awaiting approval."
                )
                for cf in open_conflicts[:3]:
                    st.markdown(f"- Conflict `{cf['conflict_id']}` on **{cf['metric_name']}**: `{cf.get('value_a')}` vs `{cf.get('value_b')}`")
            else:
                st.success("Zero open conflicts or unapproved answer drafts.")

            if failed_runs or doc_warnings:
                st.markdown("**Recent Errors & Extraction Warnings:**")
                for fr in failed_runs[:3]:
                    st.error(f"Agent `{fr['agent_id']}` ({fr['workflow_run_id']}): {fr.get('error_message') or 'Failed'}")
                for dw in doc_warnings[:3]:
                    st.warning(f"Document `{dw['original_filename']}`: `{dw['extraction_status']}`")
            else:
                st.caption("Recent Errors: None logged for this workspace.")

            st.caption(
                "Data Integrity Notice: Ground-truth scores reflect curated demo samples only when evaluated; "
                "custom uploads show NOT EVALUATED. Free Streamlit Cloud local SQLite/uploads are ephemeral across restarts."
            )

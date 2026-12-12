"""Page 1: Executive Dashboard — enterprise ESG overview, real charts, period filters, and demo loader."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
import altair as alt
import pandas as pd
import streamlit as st

from core.config import Settings
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import render_kpi_card, render_page_header
from frontend.components.workspace_context import (
    get_active_workspace,
    render_workspace_scope_banner,
    set_active_workspace,
)
from frontend.styles.theme import PALETTE
from services.benchmark_service import BenchmarkService
from services.demo_loader import load_public_demo_dataset
from services.workflow_service import WorkflowService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Executive ESG Intelligence Dashboard",
        "Real-time sustainability telemetry, verified evidence coverage, emissions breakdown, and governance queues.",
        tag="ECOTRACE INTELLIGENCE",
    )

    bench = BenchmarkService(settings, db, repo)
    wf_svc = WorkflowService(settings, db, repo)

    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Switch entity or reset session data in the sidebar Workspace Controls.")

    with db.transaction() as conn:
        docs_all = repo.list_documents(company=active_company, reporting_period=active_period)
        ev_all = repo.list_evidence(limit=5000, company=active_company, reporting_period=active_period)
        calcs_all = [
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
        qnr_row = conn.execute(
            "SELECT questionnaire_id, name, total_questions FROM questionnaires ORDER BY created_at DESC LIMIT 1;"
        ).fetchone()
        latest_answers = [
            dict(r)
            for r in conn.execute(
                """
                SELECT q.category, a.status, a.confidence
                FROM questions q
                LEFT JOIN answers a ON a.answer_id = (
                    SELECT a2.answer_id FROM answers a2
                    WHERE a2.question_pk = q.id ORDER BY a2.rowid DESC LIMIT 1
                );
                """
            ).fetchall()
        ]

    fc1, fc2 = st.columns([3.2, 1.4])
    with fc1:
        if not docs_all:
            st.info("Workspace is currently empty for this scope. Upload company files in Document Intelligence or load the curated public demo.")
    with fc2:
        if st.button("Load Public Demo Dataset", type="primary", use_container_width=True):
            with st.spinner("Ingesting public demo documents & 500-question benchmark..."):
                res = load_public_demo_dataset(settings, db, repo)
            set_active_workspace("Infosys (Public Demo)", "FY 2022-23")
            st.success(
                f"Loaded {res['ingested_docs']} new doc(s) ({res['skipped_duplicates']} already present), "
                f"{res['evidence_added']} evidence record(s), {res['questionnaire_questions']} questions."
            )
            st.rerun()

    docs = docs_all
    ev_filtered = ev_all
    calcs = calcs_all

    latest_qid = qnr_row["questionnaire_id"] if qnr_row else None
    eval_summary = bench.evaluate_ground_truth(questionnaire_id=latest_qid, company=active_company)

    total_tco2e = sum(
        (Decimal(str(c["output_tco2e"])) for c in calcs if c.get("status") == "CALCULATED" and c.get("output_tco2e") is not None),
        Decimal("0"),
    )
    open_conflicts = [c for c in conflicts_all if c["status"] == "OPEN"]
    needs_review_q = sum(1 for a in latest_answers if a.get("status") == "NEEDS_REVIEW")
    completion_pct = (
        round((eval_summary.answered_count / eval_summary.total_questions) * 100.0, 1)
        if eval_summary.total_questions > 0
        else 0.0
    )

    # Row 1: 5 Enterprise KPI Cards
    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        render_kpi_card("Documents Indexed", len(docs), f"{sum(1 for d in docs if d['extraction_status']=='EXTRACTED')} clean extracts", PALETTE["navy"])
    with k2:
        render_kpi_card("Evidence Records", len(ev_filtered), "Traceable page/cell records", PALETTE["forest"])
    with k3:
        render_kpi_card("Questionnaire Progress", f"{completion_pct}%", f"{eval_summary.answered_count}/{eval_summary.total_questions} evidence-backed", PALETTE["forest"])
    with k4:
        render_kpi_card("Calculated Emissions", f"{total_tco2e:,.2f} tCO2e", f"{sum(1 for c in calcs if c['status']=='CALCULATED')} verified runs", PALETTE["navy"])
    with k5:
        render_kpi_card("Pending Human Review", len(open_conflicts) + needs_review_q, f"{len(open_conflicts)} conflicts · {needs_review_q} answers", "#D97706" if (open_conflicts or needs_review_q) else PALETTE["forest"])

    # Row 2: Honest Evaluation & Verification Telemetry
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        val = f"{eval_summary.evidence_coverage_pct}%" if eval_summary.evidence_coverage_pct is not None else "NOT EVALUATED"
        render_kpi_card("Evidence Coverage", val, "Answered items citing DB evidence")
    with m2:
        val = f"{eval_summary.validation_pass_rate_pct}%" if eval_summary.validation_pass_rate_pct is not None else "NOT EVALUATED"
        render_kpi_card("Citation Integrity Pass", val, "Verified against SQLite evidence IDs")
    with m3:
        if len(ev_filtered) > 0 and eval_summary.extraction_accuracy_pct is not None:
            val = f"{eval_summary.extraction_accuracy_pct}%"
            cap = f"Pilot sample only (N={eval_summary.extraction_sample_size} fields)"
        else:
            val = "NOT EVALUATED"
            cap = "Pilot ground-truth N=6 requires demo docs"
        render_kpi_card("Pilot Extraction Check", val, cap)
    with m4:
        if eval_summary.answered_count > 0 and eval_summary.questionnaire_accuracy_pct is not None:
            val = f"{eval_summary.questionnaire_accuracy_pct}%"
            cap = f"Pilot sample only (N={eval_summary.benchmark_sample_size} questions)"
        else:
            val = "NOT EVALUATED"
            cap = "Run questionnaire on demo set to measure"
        render_kpi_card("Pilot Auto-Fill Check", val, cap)

    # Row 3: Interactive Charts from REAL SQLite data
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
                    .properties(height=230)
                )
                st.altair_chart(chart, use_container_width=True)
            else:
                st.info("No Scope 1/2/3 calculations recorded yet. Run calculations in the ESG Calculation Centre or execute the 12-agent workflow.")

    with ch2:
        with st.container(border=True):
            st.subheader("Questionnaire Coverage by ESG Pillar")
            if latest_answers:
                rows_cat = []
                for a in latest_answers:
                    st_label = a.get("status") or "NOT_PROCESSED"
                    rows_cat.append({"Category": a["category"], "Status": st_label})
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
                                domain=["VERIFIED", "NEEDS_REVIEW", "INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE", "NOT_PROCESSED"],
                                range=[PALETTE["forest"], "#F59E0B", "#94A3B8", "#EF4444", "#CBD5E1"],
                            ),
                        ),
                        tooltip=["Category", "Status", "Count"],
                    )
                    .properties(height=230)
                )
                st.altair_chart(chart_q, use_container_width=True)
            else:
                st.info("No questionnaire imported yet. Import the 500-row CSV or click Load Public Demo Dataset.")

    # Row 4: Document Processing & Compliance Status + Actionable Governance Queue
    b1, b2 = st.columns(2)
    with b1:
        with st.container(border=True):
            st.subheader("Document & Compliance Status")
            doc_counts = Counter(d["extraction_status"] for d in docs)
            comp_counts = Counter(c["classification"] for c in comp_all)
            st.markdown(
                f"**Documents:** {doc_counts.get('EXTRACTED', 0)} Extracted · "
                f"{doc_counts.get('PARTIAL_WITH_WARNINGS', 0)} Partial Warnings · "
                f"{doc_counts.get('EMPTY_OR_UNREADABLE', 0)} Unreadable"
            )
            if comp_counts:
                st.markdown(
                    f"**BRSR Compliance:** {comp_counts.get('DISCLOSED', 0)} Disclosed · "
                    f"{comp_counts.get('MISSING_DISCLOSURE', 0)} Missing · "
                    f"{comp_counts.get('POTENTIAL_NON_COMPLIANCE', 0)} Potential Non-Compliance · "
                    f"{comp_counts.get('NEEDS_HUMAN_REVIEW', 0)} Needs Review"
                )
            else:
                st.caption("BRSR compliance not yet evaluated for active entities.")

            st.markdown("**Recent Multi-Agent Workflows**")
            workflows = wf_svc.list_workflows(limit=5)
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
                        for w in workflows
                    ],
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.caption("No workflow executions logged yet.")

    with b2:
        with st.container(border=True):
            st.subheader("Action Queue & Cloud Storage Notice")
            if open_conflicts:
                st.warning(f"{len(open_conflicts)} open evidence conflict(s) require human sign-off in Compliance & Conflict Centre.")
                for cf in open_conflicts[:3]:
                    sev = "HIGH" if cf["conflict_type"] in {"VALUE_CONFLICT", "BOUNDARY_MISMATCH"} else "MEDIUM"
                    st.markdown(f"- **[{sev}] {cf['metric_name']}** ({cf['conflict_type']}): `{cf.get('value_a')}` vs `{cf.get('value_b')}`")
            elif needs_review_q > 0:
                st.info(f"{needs_review_q} grounded answer(s) await citation & human approval in Questionnaire Intelligence.")
            else:
                st.success("Zero open conflicts in the review queue.")

            st.caption(
                "Honesty & Storage Notice: Pilot benchmark checks (N=6 / N=12) verify demo extraction and abstention behavior only; "
                "expand ground truth before production claims. Free Streamlit Community Cloud storage is ephemeral across restarts."
            )

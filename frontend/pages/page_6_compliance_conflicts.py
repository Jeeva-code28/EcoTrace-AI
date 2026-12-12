"""Page 6: Compliance & Conflict Centre — BRSR requirement-wise checks, severity & human sign-off."""

from __future__ import annotations

from collections import Counter
import json
import streamlit as st

from compliance import ApplicabilityContext, ComplianceEngine
from core.config import Settings
from core.exceptions import EcoTraceError
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import render_kpi_card, render_page_header, status_badge_html
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from services.evidence_service import EvidenceService
from verification.evidence_verification import VerificationService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Compliance & Conflict Resolution Centre",
        "BRSR requirement-wise verification with applicability guardrails, conflict severity, and immutable human sign-off.",
        tag="BRSR & CONFLICT GOVERNANCE",
    )

    comp_engine = ComplianceEngine(db, repo)
    ver_svc = VerificationService(db, repo)
    ev_svc = EvidenceService(repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Compliance checks and conflict scans stay strictly within the active entity.")

    with st.container(border=True):
        st.subheader("Run BRSR Disclosure Evaluation")
        with st.form("comp_eval_form"):
            c1, c2, c3, c4 = st.columns(4)
            company = c1.text_input("Company Filter (optional)", value=active_company or "")
            rep_year = c2.text_input("Reporting Year (optional)", value=active_period or "")
            has_ind = c3.checkbox("Industrial / Water Facilities Applicable", value=True)
            scope3_mat = c4.checkbox("Scope 3 Material / Leadership Enabled", value=True)
            if st.form_submit_button("Evaluate BRSR Framework", type="primary"):
                results = comp_engine.evaluate_framework(
                    "BRSR",
                    context=ApplicabilityContext(
                        company=company.strip() or None,
                        reporting_year=rep_year.strip() or None,
                        has_industrial_or_water_facilities=has_ind,
                        scope3_material_or_leadership=scope3_mat,
                    ),
                )
                st.success(f"Evaluated {len(results)} BRSR disclosure rules.")
                st.rerun()

    with db.transaction() as conn:
        comp_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT cr.*, r.rule_code, r.title, r.esg_category, r.is_provisional, r.authority_source
                FROM compliance_results cr
                INNER JOIN (
                    SELECT rule_id, MAX(rowid) AS max_rowid
                    FROM compliance_results
                    WHERE (? IS NULL OR LOWER(COALESCE(company, '')) = LOWER(?))
                    GROUP BY rule_id
                ) latest ON latest.max_rowid = cr.rowid
                JOIN compliance_rules r ON r.rule_id = cr.rule_id
                ORDER BY r.rule_code ASC;
                """,
                (active_company, active_company),
            ).fetchall()
        ]
        conflict_approvals = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM approvals WHERE target_type = 'conflict' ORDER BY created_at DESC LIMIT 50;"
            ).fetchall()
        ]

    conflicts = ver_svc.list_conflicts(company=active_company)
    open_conflicts = [c for c in conflicts if c["status"] == "OPEN"]

    if comp_rows:
        counts = Counter(r["classification"] for r in comp_rows)
        if open_conflicts or counts.get("POTENTIAL_NON_COMPLIANCE", 0) > 0:
            st.error(
                f"Compliance Blocker Active: {len(open_conflicts)} unresolved evidence conflict(s) and "
                f"{counts.get('POTENTIAL_NON_COMPLIANCE', 0)} potential non-compliance item(s) prevent clean compliance sign-off."
            )

        s1, s2, s3, s4, s5 = st.columns(5)
        with s1:
            render_kpi_card("Disclosed", counts.get("DISCLOSED", 0))
        with s2:
            render_kpi_card("Missing Disclosure", counts.get("MISSING_DISCLOSURE", 0))
        with s3:
            render_kpi_card("Potential Non-Compliance", counts.get("POTENTIAL_NON_COMPLIANCE", 0))
        with s4:
            render_kpi_card("Not Applicable", counts.get("NOT_APPLICABLE", 0))
        with s5:
            render_kpi_card("Needs Human Review", counts.get("NEEDS_HUMAN_REVIEW", 0))

        st.subheader("Requirement-Wise BRSR Findings & Supporting Evidence")
        st.dataframe(
            [
                {
                    "Rule": r["rule_code"],
                    "Pillar": r["esg_category"],
                    "Title": r["title"],
                    "Classification": r["classification"],
                    "Evidence Count": len(json.loads(r.get("evidence_ids_json") or "[]")),
                    "Provisional": "Yes" if r["is_provisional"] else "No",
                    "Rationale": r["rationale"],
                }
                for r in comp_rows
            ],
            use_container_width=True,
            hide_index=True,
        )

        with st.expander("Inspect Supporting Evidence per BRSR Requirement"):
            sel_rule = st.selectbox("Select BRSR Rule", [r["rule_code"] for r in comp_rows])
            rule_row = next(r for r in comp_rows if r["rule_code"] == sel_rule)
            st.markdown(f"**{rule_row['rule_code']} — {rule_row['title']}**")
            st.markdown(status_badge_html(rule_row["classification"]), unsafe_allow_html=True)
            st.caption(f"Authority: {rule_row['authority_source']}")
            ev_ids = json.loads(rule_row.get("evidence_ids_json") or "[]")
            if not ev_ids:
                st.info("No supporting evidence linked to this requirement.")
            else:
                for eid in ev_ids[:10]:
                    ev_view = ev_svc.get_evidence_view(eid)
                    if ev_view:
                        st.markdown(f"- `{ev_view.source_reference}`: {ev_view.source_text[:260]}")
    else:
        st.info("No BRSR compliance evaluation recorded yet. Click 'Evaluate BRSR Framework' above.")

    st.divider()
    st.subheader("Conflicting Evidence Review & Resolution")
    if st.button("Scan Indexed Evidence for Conflicts"):
        detected = ver_svc.conflict_detector.detect_conflicts(
            company=active_company,
            reporting_year=active_period,
        )
        st.info(f"Conflict scan complete: {len(detected)} new conflict(s) flagged.")
        st.rerun()

    if not conflicts:
        st.success("Zero conflicts flagged across indexed evidence.")
    else:
        st.dataframe(
            [
                {
                    "Conflict ID": c["conflict_id"],
                    "Severity": json.loads(c.get("details_json") or "{}").get(
                        "severity",
                        "HIGH" if c["conflict_type"] in {"VALUE_CONFLICT", "BOUNDARY_MISMATCH"} else "MEDIUM",
                    ),
                    "Metric": c["metric_name"],
                    "Conflict Type": c["conflict_type"],
                    "Value A": c.get("value_a") or "-",
                    "Value B": c.get("value_b") or "-",
                    "Status": c["status"],
                    "Resolved Value": c.get("resolved_value") or "-",
                }
                for c in conflicts
            ],
            use_container_width=True,
            hide_index=True,
        )

        if open_conflicts:
            selected_cid = st.selectbox(
                "Resolve Open Conflict Side-by-Side",
                [c["conflict_id"] for c in open_conflicts],
                format_func=lambda cid: next((f"{c['conflict_id']} — {c['metric_name']} ({c['conflict_type']})" for c in open_conflicts if c["conflict_id"] == cid), cid),
            )
            conf = next(c for c in open_conflicts if c["conflict_id"] == selected_cid)
            ev_a = ev_svc.get_evidence_view(conf["evidence_a_id"])
            ev_b = ev_svc.get_evidence_view(conf["evidence_b_id"])

            col_a, col_b = st.columns(2)
            with col_a:
                with st.container(border=True):
                    st.markdown(f"**Evidence A (`{conf['evidence_a_id']}`)**")
                    if ev_a:
                        st.caption(ev_a.source_reference)
                        st.markdown(f"Value: `{ev_a.value_raw} {ev_a.unit or ''}` · Period: `{ev_a.reporting_period or ev_a.reporting_year}`")
                        st.text(ev_a.source_text[:450])
            with col_b:
                with st.container(border=True):
                    st.markdown(f"**Evidence B (`{conf['evidence_b_id']}`)**")
                    if ev_b:
                        st.caption(ev_b.source_reference)
                        st.markdown(f"Value: `{ev_b.value_raw} {ev_b.unit or ''}` · Period: `{ev_b.reporting_period or ev_b.reporting_year}`")
                        st.text(ev_b.source_text[:450])

            with st.form("resolve_conflict_form"):
                rc1, rc2, rc3 = st.columns(3)
                resolved_val = rc1.text_input("Authorised Resolved Value", value=conf.get("value_a") or "")
                reviewer = rc2.text_input("Reviewer Name", value="Sustainability Controller")
                decision = rc3.selectbox("Decision", ["RESOLVED", "ESCALATED"])
                rationale = st.text_input("Reviewer Comments / Justification", placeholder="Explain why this evidence or boundary is authoritative.")
                if st.form_submit_button("Commit Human Resolution", type="primary"):
                    try:
                        res = ver_svc.resolve_conflict(
                            conflict_id=conf["conflict_id"],
                            resolved_value=resolved_val,
                            reviewer_name=reviewer,
                            rationale=rationale,
                            decision=decision,
                        )
                        st.success(f"Conflict `{res['conflict_id']}` -> `{res['status']}` (`{res['approval_id']}`).")
                        st.rerun()
                    except EcoTraceError as exc:
                        st.error(str(exc))

    if conflict_approvals:
        with st.expander("Conflict Resolution & Approval History"):
            st.dataframe(
                [
                    {
                        "Approval ID": a["approval_id"],
                        "Conflict ID": a["target_id"],
                        "Decision": a["decision"],
                        "Reviewer": a["reviewer_name"],
                        "Comments": a["rationale"],
                        "Timestamp": a["created_at"],
                    }
                    for a in conflict_approvals
                ],
                use_container_width=True,
                hide_index=True,
            )

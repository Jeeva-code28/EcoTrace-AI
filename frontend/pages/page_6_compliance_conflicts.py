"""Page 6: Compliance & Conflict Centre — configurable BRSR checks & side-by-side human conflict resolution."""

from __future__ import annotations

from collections import Counter
import json
import streamlit as st

from compliance import ApplicabilityContext, ComplianceEngine
from core.config import Settings
from core.exceptions import EcoTraceError
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import render_empty_state, render_kpi_card, render_page_header, status_badge_html
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from services.evidence_service import EvidenceService
from verification.evidence_verification import VerificationService


def _actual_vs_est(ev: dict | None, details: dict, side: str) -> str:
    if not ev:
        return "-"
    src_t = str(ev.get("source_type") or "").lower()
    txt = str(ev.get("source_text") or "").lower()
    if "estimate" in src_t or "estimated" in txt:
        return "Estimated"
    if src_t:
        return f"Actual ({src_t})"
    return "Primary / Reported"


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Compliance & Conflict Resolution Centre",
        "Requirement-wise BRSR verification with applicability/materiality guardrails, extensible framework hooks, and side-by-side conflict governance.",
        tag="BRSR & CONFLICT GOVERNANCE",
    )

    comp_engine = ComplianceEngine(db, repo)
    ver_svc = VerificationService(db, repo)
    ev_svc = EvidenceService(repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Compliance checks and conflict scans stay strictly within the active entity.")

    with st.container(border=True):
        st.subheader("Run Disclosure Compliance Evaluation")
        with st.form("comp_eval_form"):
            c0, c1, c2, c3, c4 = st.columns([1.2, 1.3, 1, 1.2, 1.2])
            framework_choice = c0.selectbox(
                "Framework Rule Pack",
                ["BRSR (Active)", "GRI (Extensible Pack)", "IFRS S1/S2 (Extensible Pack)", "ESRS (Extensible Pack)", "GHG Protocol (Extensible Pack)"],
            )
            company = c1.text_input("Company Filter (optional)", value=active_company or "")
            rep_year = c2.text_input("Reporting Year (optional)", value=active_period or "")
            has_ind = c3.checkbox("Industrial / Water Facilities Applicable", value=True)
            scope3_mat = c4.checkbox("Scope 3 Material / Leadership Enabled", value=True)
            if st.form_submit_button("Evaluate Framework Compliance", type="primary"):
                fw_code = framework_choice.split(" ")[0].strip()
                if fw_code != "BRSR":
                    st.info(
                        f"'{framework_choice}' is registered in the extensible framework architecture (`compliance/frameworks/`), "
                        "while verified rule definitions are currently populated for BRSR only."
                    )
                else:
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
                SELECT cr.*, r.rule_code, r.title, r.esg_category, r.applicability_condition,
                       r.materiality_required, r.is_provisional, r.authority_source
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
    conflict_approvals = repo.list_approvals(company=active_company, target_type="conflict", limit=50)

    conflicts = ver_svc.list_conflicts(company=active_company)
    open_conflicts = [c for c in conflicts if c["status"] in {"OPEN", "REQUEST_ADDITIONAL_EVIDENCE"}]

    if comp_rows:
        counts = Counter(r["classification"] for r in comp_rows)
        if open_conflicts or counts.get("POTENTIAL_NON_COMPLIANCE", 0) > 0:
            st.error(
                f"Compliance Blocker Active: {len(open_conflicts)} unresolved evidence conflict(s) and "
                f"{counts.get('POTENTIAL_NON_COMPLIANCE', 0)} potential non-compliance item(s) prevent clean compliance sign-off."
            )

        s0, s1, s2, s3, s4, s5 = st.columns(6)
        with s0:
            render_kpi_card("Evaluated", len(comp_rows))
        with s1:
            render_kpi_card("Disclosed", counts.get("DISCLOSED", 0))
        with s2:
            render_kpi_card("Missing Disclosure", counts.get("MISSING_DISCLOSURE", 0))
        with s3:
            render_kpi_card("Non-Compliance Risk", counts.get("POTENTIAL_NON_COMPLIANCE", 0))
        with s4:
            render_kpi_card("Not Applicable", counts.get("NOT_APPLICABLE", 0))
        with s5:
            render_kpi_card("Needs Human Review", counts.get("NEEDS_HUMAN_REVIEW", 0))

        st.subheader("Requirement-Wise Compliance Matrix & Source References")
        comp_table = []
        for r in comp_rows:
            ev_ids = json.loads(r.get("evidence_ids_json") or "[]")
            refs = []
            ev_preview = []
            for eid in ev_ids[:2]:
                ev_v = ev_svc.get_evidence_view(eid)
                if ev_v:
                    refs.append(ev_v.source_reference)
                    ev_preview.append(f"{ev_v.value_raw or ''} {ev_v.unit or ''}".strip() or ev_v.source_text[:45])
            comp_table.append(
                {
                    "Requirement": f"{r['rule_code']} — {r['title']}",
                    "Pillar": r["esg_category"],
                    "Applicability": r.get("applicability_condition") or "Always Applicable",
                    "Materiality": "Materiality Required" if r.get("materiality_required") else "Core Requirement",
                    "Evidence Count": len(ev_ids),
                    "Evidence Summary": "; ".join(ev_preview) if ev_preview else "-",
                    "Source Reference": "; ".join(refs) if refs else "-",
                    "Rule Reference": r["authority_source"],
                    "Decision": r["classification"],
                    "Explanation": r["rationale"],
                }
            )
        st.dataframe(comp_table, use_container_width=True, hide_index=True)

        with st.expander("Inspect Detailed Supporting Evidence per Requirement"):
            sel_rule = st.selectbox("Select BRSR Rule", [r["rule_code"] for r in comp_rows])
            rule_row = next(r for r in comp_rows if r["rule_code"] == sel_rule)
            st.markdown(f"**{rule_row['rule_code']} — {rule_row['title']}**")
            st.markdown(status_badge_html(rule_row["classification"]), unsafe_allow_html=True)
            st.caption(f"Rule Reference: {rule_row['authority_source']} | Applicability: {rule_row.get('applicability_condition') or 'Always'}")
            ev_ids = json.loads(rule_row.get("evidence_ids_json") or "[]")
            if not ev_ids:
                st.info("No supporting evidence linked to this requirement.")
            else:
                for eid in ev_ids[:10]:
                    ev_view = ev_svc.get_evidence_view(eid)
                    if ev_view:
                        st.markdown(f"- **`{ev_view.evidence_id}`** (`{ev_view.source_reference}`): {ev_view.source_text[:280]}")
    else:
        render_empty_state(
            "No Compliance Evaluation Recorded Yet",
            "Click 'Evaluate Framework Compliance' above to evaluate configured BRSR requirements against your workspace evidence.",
        )

    st.divider()
    st.subheader("Conflicting Evidence Centre & Human Governance")
    if st.button("Scan Indexed Evidence for Conflicts"):
        detected = ver_svc.conflict_detector.detect_conflicts(
            company=active_company,
            reporting_year=active_period,
        )
        st.info(f"Conflict scan complete: {len(detected)} new conflict(s) flagged.")
        st.rerun()

    if not conflicts:
        st.success("Zero conflicts flagged across indexed evidence for this workspace.")
    else:
        conf_rows = []
        for c in conflicts:
            details = json.loads(c.get("details_json") or "{}")
            ev_a = repo.get_evidence(c["evidence_a_id"])
            ev_b = repo.get_evidence(c["evidence_b_id"])
            conf_rows.append(
                {
                    "Conflict ID": c["conflict_id"],
                    "Metric": c["metric_name"],
                    "Source A": (ev_a.get("source_document") if ev_a else details.get("doc_a")) or "-",
                    "Source B": (ev_b.get("source_document") if ev_b else details.get("doc_b")) or "-",
                    "Value & Unit A": f"{c.get('value_a') or '-'} ({(ev_a.get('unit') if ev_a else '-') or '-'})",
                    "Value & Unit B": f"{c.get('value_b') or '-'} ({(ev_b.get('unit') if ev_b else '-') or '-'})",
                    "Periods (A vs B)": f"{details.get('period_a') or '-'} vs {details.get('period_b') or '-'}",
                    "Facilities": f"{(ev_a.get('facility') if ev_a else '-') or '-'} / {(ev_b.get('facility') if ev_b else '-') or '-'}",
                    "Boundaries": f"{details.get('boundary_a') or '-'} vs {details.get('boundary_b') or '-'}",
                    "Actual vs Est": f"{_actual_vs_est(ev_a, details, 'a')} / {_actual_vs_est(ev_b, details, 'b')}",
                    "Classification": c["conflict_type"],
                    "Status": c["status"],
                    "Resolved Value": c.get("resolved_value") or "-",
                }
            )
        st.dataframe(conf_rows, use_container_width=True, hide_index=True)

        if open_conflicts:
            selected_cid = st.selectbox(
                "Review & Resolve Open Conflict Side-by-Side",
                [c["conflict_id"] for c in open_conflicts],
                format_func=lambda cid: next((f"{c['conflict_id']} — {c['metric_name']} ({c['conflict_type']}) [{c['status']}]" for c in open_conflicts if c["conflict_id"] == cid), cid),
            )
            conf = next(c for c in open_conflicts if c["conflict_id"] == selected_cid)
            ev_a = ev_svc.get_evidence_view(conf["evidence_a_id"])
            ev_b = ev_svc.get_evidence_view(conf["evidence_b_id"])

            col_a, col_b = st.columns(2)
            with col_a:
                with st.container(border=True):
                    st.markdown(f"**Source A (`{conf['evidence_a_id']}`)**")
                    if ev_a:
                        st.caption(ev_a.source_reference)
                        st.markdown(
                            f"Value: `{ev_a.value_raw} {ev_a.unit or ''}` · Period: `{ev_a.reporting_period or ev_a.reporting_year}`  \n"
                            f"Facility: `{ev_a.facility or '-'}` · Boundary: `{ev_a.organisational_boundary or '-'}` · Source: `{ev_a.source_type}`"
                        )
                        st.text(ev_a.source_text[:450])
            with col_b:
                with st.container(border=True):
                    st.markdown(f"**Source B (`{conf['evidence_b_id']}`)**")
                    if ev_b:
                        st.caption(ev_b.source_reference)
                        st.markdown(
                            f"Value: `{ev_b.value_raw} {ev_b.unit or ''}` · Period: `{ev_b.reporting_period or ev_b.reporting_year}`  \n"
                            f"Facility: `{ev_b.facility or '-'}` · Boundary: `{ev_b.organisational_boundary or '-'}` · Source: `{ev_b.source_type}`"
                        )
                        st.text(ev_b.source_text[:450])

            with st.form("resolve_conflict_form"):
                rc1, rc2, rc3 = st.columns(3)
                resolved_val = rc1.text_input("Authorised Resolved Value / Action Note", value=conf.get("value_a") or "")
                reviewer = rc2.text_input("Reviewer Name", value="Sustainability Controller")
                decision = rc3.selectbox(
                    "Governance Action",
                    ["RESOLVED", "COMPARABILITY_MISMATCH", "REQUEST_ADDITIONAL_EVIDENCE", "ESCALATED"],
                )
                rationale = st.text_input("Reviewer Comments / Justification", placeholder="Explain why one source is authoritative or why additional evidence / mismatch is flagged.")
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
                        "Decision": json.loads(a.get("new_state_json") or "{}").get("action") or a["decision"],
                        "Reviewer": a["reviewer_name"],
                        "Comments": a["rationale"],
                        "Timestamp": a["created_at"],
                    }
                    for a in conflict_approvals
                ],
                use_container_width=True,
                hide_index=True,
            )

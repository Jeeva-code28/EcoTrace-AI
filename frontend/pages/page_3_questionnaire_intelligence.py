"""Page 3: Questionnaire Intelligence — 300–1,000Q Hybrid RAG, citations, retry, review & exports."""

from __future__ import annotations

import json
import streamlit as st

from core.config import Settings
from core.exceptions import EcoTraceError
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import (
    paginate_items,
    render_empty_state,
    render_kpi_card,
    render_page_header,
    status_badge_html,
)
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from retrieval import RetrievalFilters
from services.evidence_service import EvidenceService
from services.llm_service import GEMINI_PRIVACY_NOTICE
from services.questionnaire_service import QuestionnaireService
from verification.citation_validation import validate_answer_citations
from verification.evidence_verification import VerificationService


def _review_action_label(status: str, is_locked: bool) -> str:
    if is_locked or status == "VERIFIED":
        return "Locked (Approved)"
    if status == "NEEDS_REVIEW":
        return "Review & Approve"
    if status == "CONFLICT_DETECTED":
        return "Resolve Conflict"
    if status in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"}:
        return "Upload Evidence / Retry"
    if status == "CALCULATED":
        return "Inspect Calculation"
    return "Run Auto-Fill"


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Questionnaire Intelligence (Hybrid RAG)",
        "Import 300–1,000+ ESG questions, run batched Hybrid RAG, inspect evidence citations, retry gaps, and lock verified answers.",
        tag="HYBRID RAG + CITATION GUARD",
    )

    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=True)
    ver_svc = VerificationService(db, repo)
    ev_svc = EvidenceService(repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Hybrid RAG retrieves evidence scoped to your active workspace by default.")

    with st.expander("Import Questionnaire (CSV / XLSX) or Add Manual Question", expanded=False):
        tab_import, tab_manual = st.tabs(["Import CSV / XLSX", "Manual Question Entry"])
        with tab_import:
            with st.form("import_qnr_form", clear_on_submit=True):
                q_file = st.file_uploader("Upload Questionnaire (CSV or XLSX)", type=["csv", "xlsx", "xlsm"])
                q_name = st.text_input("Questionnaire Name (optional)")
                imp_btn = st.form_submit_button("Import Questionnaire", type="primary")
            if imp_btn:
                if not q_file:
                    st.warning("Select a CSV or XLSX questionnaire file.")
                else:
                    try:
                        res = q_svc.import_bytes(
                            q_file.name,
                            q_file.getvalue(),
                            name=q_name.strip() or None,
                            company=active_company,
                            reporting_period=active_period,
                        )
                        st.success(f"Imported **{res.imported_count}** questions into `{res.name}`.")
                        if res.row_errors:
                            st.warning(f"{res.error_count} malformed row(s) flagged:")
                            st.dataframe([{"Row": e.row_number, "ID": e.question_id, "Error": e.message} for e in res.row_errors], width="stretch", hide_index=True)
                    except EcoTraceError as exc:
                        st.error(str(exc))

        with tab_manual:
            with st.form("manual_q_form", clear_on_submit=True):
                m_text = st.text_area("Question Text")
                mc1, mc2 = st.columns(2)
                m_cat = mc1.selectbox("Category", ["Environmental", "Social", "Governance"])
                m_unit = mc2.text_input("Expected Unit (optional)", placeholder="tCO2e, MWh, KL...")
                if st.form_submit_button("Add Question", type="primary"):
                    try:
                        qid_created, q_rec = q_svc.add_manual_question(
                            question_text=m_text,
                            category=m_cat,
                            expected_unit=m_unit.strip() or None,
                            company=active_company,
                            reporting_period=active_period,
                        )
                        st.success(f"Added `{q_rec.question_id}` to `{qid_created}`.")
                    except EcoTraceError as exc:
                        st.error(str(exc))

    show_unassigned = False
    if active_company:
        show_unassigned = st.checkbox(
            "Include Legacy / Unassigned Questionnaires",
            value=False,
            help="Show questionnaires imported before workspace tagging so you can assign or reuse them.",
        )

    qnrs = repo.list_questionnaires(company=active_company, include_unassigned=show_unassigned)

    if not qnrs:
        render_empty_state(
            "No Questionnaires Scoped to This Workspace",
            "Import a CSV/XLSX ESG questionnaire above (automatically tagged to the active workspace), "
            "check 'Include Legacy / Unassigned Questionnaires', or click 'Load Public Demo Dataset' on the Executive Dashboard.",
        )
        return

    qc1, qc2 = st.columns([3, 1.3])
    selected_qnr_id = qc1.selectbox(
        "Active Questionnaire",
        [q["questionnaire_id"] for q in qnrs],
        format_func=lambda qid: next(
            (
                f"{q['name']} ({q['total_questions']} questions)"
                + (f" · [{q['company']}]" if q.get("company") else " · [Unassigned]")
                for q in qnrs
                if q["questionnaire_id"] == qid
            ),
            qid,
        ),
    )
    selected_qnr_obj = next(q for q in qnrs if q["questionnaire_id"] == selected_qnr_id)
    if active_company and not selected_qnr_obj.get("company"):
        with qc2:
            st.write("")
            if st.button(f"Assign to {active_company}", width="stretch"):
                repo.assign_questionnaire_workspace(selected_qnr_id, active_company, active_period)
                st.success(f"Assigned `{selected_qnr_obj['name']}` to `{active_company}`.")
                st.rerun()

    rows = q_svc.get_questionnaire_answers(selected_qnr_id)
    env_cnt = sum(1 for r in rows if r.get("category") == "Environmental")
    soc_cnt = sum(1 for r in rows if r.get("category") == "Social")
    gov_cnt = sum(1 for r in rows if r.get("category") == "Governance")
    processed_cnt = sum(1 for r in rows if r.get("answer_status"))
    answered_cnt = sum(
        1 for r in rows
        if r.get("answer_status") in {"VERIFIED", "CALCULATED", "NEEDS_REVIEW", "CONFLICT_DETECTED"}
    )
    remaining_cnt = len(rows) - answered_cnt

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_card("Total Questions", len(rows), f"Processed: {processed_cnt}/{len(rows)}")
    with k2:
        render_kpi_card("Answered (Evidence/Calc)", answered_cnt, f"{sum(1 for r in rows if r.get('answer_status') == 'VERIFIED')} locked verified")
    with k3:
        render_kpi_card("Remaining / Gaps", remaining_cnt, f"{sum(1 for r in rows if r.get('answer_status') in {'INSUFFICIENT_EVIDENCE', 'MISSING_DISCLOSURE'})} abstained")
    with k4:
        render_kpi_card("ESG Pillar Split", f"E:{env_cnt} · S:{soc_cnt} · G:{gov_cnt}", "Environmental · Social · Governance")

    with st.container(border=True):
        st.subheader("Batched Hybrid RAG Execution & Retry")
        c1, c2, c3, c4 = st.columns(4)
        batch_size = c1.number_input("Batch Size", min_value=10, max_value=100, value=35, step=5)
        max_q = c2.number_input("Max Questions (0 = All)", min_value=0, max_value=1000, value=50, step=25)
        use_semantic = c3.checkbox("FastEmbed Semantic Search", value=True)
        use_llm = c4.checkbox(
            "Gemini Grounded Synthesis",
            value=False,
            disabled=not settings.llm_active,
            help="Active only when GEMINI_API_KEY is configured and ENABLE_LLM=true.",
        )
        if use_llm:
            st.warning(GEMINI_PRIVACY_NOTICE)

        cross_entity = st.checkbox(
            "Search Across All Indexed Entities (disable active workspace isolation)",
            value=False,
            disabled=active_company is None,
        )
        rag_filters = None
        if active_company and not cross_entity:
            rag_filters = RetrievalFilters(company=active_company, reporting_period=active_period)
            st.caption(f"Retrieval scoped strictly to **{active_company}** ({active_period or 'All Periods'}).")

        b1, b2, b3 = st.columns([1.3, 1.3, 2.2])
        if b1.button("Run Questionnaire Auto-Fill", type="primary", width="stretch"):
            runner = QuestionnaireService(settings, db, repo, enable_semantic=use_semantic)
            prog = st.progress(0.0, text="Processing questionnaire batches...")
            try:
                res = runner.process_questionnaire(
                    selected_qnr_id,
                    filters=rag_filters,
                    batch_size=int(batch_size),
                    max_questions=None if max_q == 0 else int(max_q),
                    use_llm=use_llm,
                    progress_callback=lambda d, t: prog.progress(d / max(1, t), text=f"Processed {d}/{t}..."),
                )
                prog.empty()
                st.success(
                    f"Processed {res.processed_count} questions via `{res.retrieval_mode}`: "
                    f"{res.verified_or_review_count} grounded (`NEEDS_REVIEW`), {res.insufficient_count} abstained."
                )
                st.rerun()
            except EcoTraceError as exc:
                prog.empty()
                st.error(str(exc))

        if b2.button("Retry Unanswered / Gaps", width="stretch"):
            runner = QuestionnaireService(settings, db, repo, enable_semantic=use_semantic)
            prog = st.progress(0.0, text="Retrying abstained and unprocessed questions...")
            try:
                res = runner.process_questionnaire(
                    selected_qnr_id,
                    filters=rag_filters,
                    batch_size=int(batch_size),
                    max_questions=None if max_q == 0 else int(max_q),
                    use_llm=use_llm,
                    only_incomplete=True,
                    progress_callback=lambda d, t: prog.progress(d / max(1, t), text=f"Retried {d}/{t}..."),
                )
                prog.empty()
                st.info(
                    f"Retried {res.processed_count} incomplete questions: "
                    f"{res.verified_or_review_count} grounded, {res.insufficient_count} still abstained. Approved answers stayed locked."
                )
                st.rerun()
            except EcoTraceError as exc:
                prog.empty()
                st.error(str(exc))

        b3.caption("Note: `INSUFFICIENT_EVIDENCE` indicates no matching uploaded source; `MISSING_DISCLOSURE` indicates an evaluated disclosure gap. Only citation-checked, human-approved answers become `VERIFIED`.")

    # Filters & Pagination
    f1, f2, f3 = st.columns(3)
    search_txt = f1.text_input("Search Questions, Metrics, or Answers", "")
    cat_filter = f2.selectbox("ESG Category", ["All", "Environmental", "Social", "Governance", "General ESG"])
    status_filter = f3.selectbox(
        "Status",
        [
            "All",
            "VERIFIED",
            "CALCULATED",
            "NEEDS_REVIEW",
            "INSUFFICIENT_EVIDENCE",
            "MISSING_DISCLOSURE",
            "CONFLICT_DETECTED",
            "NOT_PROCESSED",
        ],
    )

    filtered = []
    for r in rows:
        st_val = r.get("answer_status") or "NOT_PROCESSED"
        if cat_filter != "All" and r.get("category") != cat_filter:
            continue
        if status_filter != "All" and st_val != status_filter:
            continue
        if search_txt.strip():
            needle = search_txt.strip().lower()
            if needle not in f"{r['question_id']} {r['question_text']} {r.get('answer_text') or ''} {r.get('answer_mapped_metric') or r.get('mapped_metric') or ''}".lower():
                continue
        filtered.append(r)

    paged_rows, _, _ = paginate_items(filtered, 25, "qnr_rows")
    table_data = []
    for r in paged_rows:
        st_val = r.get("answer_status") or "NOT_PROCESSED"
        cit_status = "-"
        if r.get("answer_id"):
            cit_res = validate_answer_citations(
                {
                    "answer_id": r["answer_id"],
                    "status": st_val,
                    "evidence_ids_json": r.get("evidence_ids_json") or "[]",
                    "source_reference": r.get("source_reference"),
                },
                repo,
            )
            cit_status = "ABSTAINED" if st_val in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"} else ("PASS" if cit_res.passed else "FAIL")
        table_data.append(
            {
                "Question ID": r["question_id"],
                "ESG Category": r["category"],
                "Original Question": r["question_text"][:90],
                "Mapped Metric": r.get("answer_mapped_metric") or r.get("mapped_metric") or "-",
                "Answer": (r.get("answer_text") or "Not processed")[:110],
                "Unit": r.get("expected_unit") or "-",
                "Confidence": round(float(r.get("confidence") or 0.0), 3),
                "Evidence Reference": r.get("source_reference") or "-",
                "Citation Check": cit_status,
                "Status": st_val,
                "Review Action": _review_action_label(st_val, bool(r.get("is_locked"))),
            }
        )
    st.dataframe(table_data, width="stretch", hide_index=True)

    # Human Review, Citation Viewer, Edit & Bulk Approval
    answered_only = [r for r in filtered if r.get("answer_id")]
    if answered_only:
        col_rev, col_bulk = st.columns([1.45, 1])
        with col_rev:
            with st.container(border=True):
                st.subheader("Single Answer Review, Citations & Approval")
                chosen_qid = st.selectbox("Select Question ID", [r["question_id"] for r in answered_only])
                chosen = next(r for r in answered_only if r["question_id"] == chosen_qid)
                st.markdown(f"**Question ({chosen['category']}):** {chosen['question_text']}")
                st.markdown(f"**Status:** {status_badge_html(chosen.get('answer_status') or 'UNKNOWN')}", unsafe_allow_html=True)
                st.markdown(f"**Mapped Metric:** `{chosen.get('answer_mapped_metric') or chosen.get('mapped_metric') or '-'}` · **Citations:** `{chosen.get('source_reference') or 'None'}`")

                ev_ids = json.loads(chosen.get("evidence_ids_json") or "[]")
                with st.expander(f"Citation Viewer ({len(ev_ids)} linked evidence record(s))", expanded=False):
                    if not ev_ids:
                        st.info("No supporting evidence IDs attached (abstained).")
                    else:
                        for eid in ev_ids:
                            ev = ev_svc.get_evidence_view(eid)
                            if ev:
                                st.markdown(f"- **`{ev.evidence_id}`** | `{ev.source_reference}` (`{ev.extraction_method}`, conf={ev.extraction_confidence})")
                                st.caption(ev.source_text[:450])

                edited_text = st.text_area(
                    "Answer Text (Editable before lock)",
                    value=chosen.get("answer_text") or "",
                    height=105,
                    disabled=bool(chosen.get("is_locked")),
                    key=f"edit_ans_{chosen['answer_id']}",
                )
                rc1, rc2 = st.columns(2)
                reviewer = rc1.text_input("Reviewer Name", value="Lead ESG Reviewer")
                rationale = rc2.text_input("Reviewer Comments / Audit Rationale", value="Verified against primary citation.")

                ac1, ac2, ac3 = st.columns(3)
                if ac1.button("Save Edited Text", disabled=bool(chosen.get("is_locked"))):
                    try:
                        ver_svc.update_answer_text(
                            answer_id=chosen["answer_id"],
                            new_answer_text=edited_text,
                            editor_name=reviewer,
                            rationale=rationale,
                        )
                        st.success("Answer text updated (audit logged).")
                        st.rerun()
                    except EcoTraceError as exc:
                        st.error(str(exc))
                if ac2.button("Approve & Lock", type="primary", disabled=bool(chosen.get("is_locked"))):
                    try:
                        out = ver_svc.approve_answer(
                            answer_id=chosen["answer_id"],
                            reviewer_name=reviewer,
                            rationale=rationale,
                            decision="APPROVED",
                        )
                        st.success(f"Approved -> `{out['status']}` (`{out['approval_id']}`).")
                        st.rerun()
                    except EcoTraceError as exc:
                        st.error(str(exc))
                if ac3.button("Reject / Flag Review", disabled=bool(chosen.get("is_locked"))):
                    try:
                        out = ver_svc.approve_answer(
                            answer_id=chosen["answer_id"],
                            reviewer_name=reviewer,
                            rationale=rationale,
                            decision="REJECTED",
                        )
                        st.warning(f"Marked `{out['status']}`.")
                        st.rerun()
                    except EcoTraceError as exc:
                        st.error(str(exc))

        with col_bulk:
            with st.container(border=True):
                st.subheader("Bulk Approve Eligible Answers")
                st.caption("Promotes ONLY `NEEDS_REVIEW` answers that pass citation checks AND meet the confidence threshold.")
                min_conf = st.slider("Minimum Confidence", 0.30, 0.95, 0.55, 0.05)
                b_rev = st.text_input("Bulk Reviewer", value="Lead ESG Reviewer")
                b_rat = st.text_input("Bulk Approval Note", value="Citation-verified batch sign-off.")
                if st.button("Bulk Approve Eligible", type="primary", width="stretch"):
                    try:
                        res_b = ver_svc.bulk_approve_eligible_answers(
                            questionnaire_id=selected_qnr_id,
                            reviewer_name=b_rev,
                            rationale=b_rat,
                            min_confidence=float(min_conf),
                        )
                        st.success(f"Approved {res_b['approved_count']} eligible answer(s); skipped {res_b['skipped_count']} ineligible.")
                        st.rerun()
                    except EcoTraceError as exc:
                        st.error(str(exc))

    ex1, ex2, _ = st.columns([1.2, 1.2, 3])
    ex1.download_button(
        "Export Questionnaire (CSV)",
        data=q_svc.export_answers_csv(selected_qnr_id).encode("utf-8"),
        file_name=f"{selected_qnr_id}_answers.csv",
        mime="text/csv",
        width="stretch",
    )
    ex2.download_button(
        "Export Questionnaire (Excel .xlsx)",
        data=q_svc.export_answers_xlsx(selected_qnr_id),
        file_name=f"{selected_qnr_id}_answers.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
    )

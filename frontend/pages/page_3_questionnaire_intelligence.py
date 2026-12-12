"""Page 3: Questionnaire Intelligence — 500-row Hybrid RAG, citation checks, editing & bulk approval."""

from __future__ import annotations

import json
import streamlit as st

from core.config import Settings
from core.exceptions import EcoTraceError
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import paginate_items, render_kpi_card, render_page_header, status_badge_html
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from retrieval import RetrievalFilters
from services.llm_service import GEMINI_PRIVACY_NOTICE
from services.questionnaire_service import QuestionnaireService
from verification.citation_validation import validate_answer_citations
from verification.evidence_verification import VerificationService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Questionnaire Intelligence (500-Question Hybrid RAG)",
        "Auto-fill ESG questionnaires with strict evidence citation checks, editable review, bulk approval, and Excel/CSV export.",
        tag="HYBRID RAG + CITATION GUARD",
    )

    q_svc = QuestionnaireService(settings, db, repo, enable_semantic=True)
    ver_svc = VerificationService(db, repo)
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
                        res = q_svc.import_bytes(q_file.name, q_file.getvalue(), name=q_name.strip() or None)
                        st.success(f"Imported **{res.imported_count}** questions into `{res.name}`.")
                        if res.row_errors:
                            st.warning(f"{res.error_count} malformed row(s) flagged:")
                            st.dataframe([{"Row": e.row_number, "ID": e.question_id, "Error": e.message} for e in res.row_errors], use_container_width=True, hide_index=True)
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
                            question_text=m_text, category=m_cat, expected_unit=m_unit.strip() or None
                        )
                        st.success(f"Added `{q_rec.question_id}` to `{qid_created}`.")
                    except EcoTraceError as exc:
                        st.error(str(exc))

    with db.transaction() as conn:
        qnrs = [dict(r) for r in conn.execute("SELECT * FROM questionnaires ORDER BY created_at DESC;").fetchall()]

    if not qnrs:
        st.info("No questionnaires loaded yet. Import a CSV/XLSX above or click 'Load Public Demo Dataset' on the Executive Dashboard.")
        return

    selected_qnr_id = st.selectbox(
        "Active Questionnaire",
        [q["questionnaire_id"] for q in qnrs],
        format_func=lambda qid: next((f"{q['name']} ({q['total_questions']} questions)" for q in qnrs if q["questionnaire_id"] == qid), qid),
    )

    rows = q_svc.get_questionnaire_answers(selected_qnr_id)
    verified_cnt = sum(1 for r in rows if r.get("answer_status") == "VERIFIED")
    review_cnt = sum(1 for r in rows if r.get("answer_status") == "NEEDS_REVIEW")
    abstained_cnt = sum(1 for r in rows if r.get("answer_status") in {"INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE"})
    pending_cnt = sum(1 for r in rows if not r.get("answer_status"))

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_card("Total Questions", len(rows))
    with k2:
        render_kpi_card("Human Verified", verified_cnt, "Citation-checked & approved")
    with k3:
        render_kpi_card("Needs Review", review_cnt, "Grounded draft awaiting sign-off")
    with k4:
        render_kpi_card("Abstained / Pending", abstained_cnt + pending_cnt, f"{abstained_cnt} abstained · {pending_cnt} not run")

    with st.container(border=True):
        st.subheader("Batched Hybrid RAG Execution")
        c1, c2, c3, c4 = st.columns(4)
        batch_size = c1.number_input("Batch Size", min_value=10, max_value=100, value=35, step=5)
        max_q = c2.number_input("Max Questions (0 = All 500)", min_value=0, max_value=1000, value=50, step=25)
        use_semantic = c3.checkbox("FastEmbed Semantic Search", value=True)
        use_llm = c4.checkbox(
            "Gemini Grounded Synthesis",
            value=False,
            disabled=not settings.llm_active,
            help="Active only when GEMINI_API_KEY is configured and ENABLE_LLM=true.",
        )
        if use_llm:
            st.warning(GEMINI_PRIVACY_NOTICE)

        b1, b2 = st.columns([1.4, 2.6])
        cross_entity = st.checkbox(
            "Search Across All Indexed Entities (disable active workspace isolation)",
            value=False,
            disabled=active_company is None,
        )
        rag_filters = None
        if active_company and not cross_entity:
            rag_filters = RetrievalFilters(company=active_company, reporting_period=active_period)
            b2.info(f"Retrieval scoped strictly to **{active_company}** ({active_period or 'All Periods'}).")

        if b1.button("Run Questionnaire Auto-Fill", type="primary", use_container_width=True):
            runner = QuestionnaireService(settings, db, repo, enable_semantic=use_semantic)
            prog = st.progress(0.0, text="Processing questionnaire batches...")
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
        b2.caption("Note: Auto-generated answers always enter `NEEDS_REVIEW` and never become `VERIFIED` until citations pass and a human approves.")

    # Filters & Pagination
    f1, f2, f3 = st.columns(3)
    search_txt = f1.text_input("Search Questions / Answers", "")
    cat_filter = f2.selectbox("Category", ["All", "Environmental", "Social", "Governance", "General ESG"])
    status_filter = f3.selectbox(
        "Status",
        ["All", "VERIFIED", "NEEDS_REVIEW", "INSUFFICIENT_EVIDENCE", "MISSING_DISCLOSURE", "NOT_PROCESSED"],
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
            if needle not in f"{r['question_id']} {r['question_text']} {r.get('answer_text') or ''}".lower():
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
                "Category": r["category"],
                "Question": r["question_text"][:95],
                "Answer": (r.get("answer_text") or "Not processed")[:115],
                "Source Ref": r.get("source_reference") or "-",
                "Confidence": round(float(r.get("confidence") or 0.0), 3),
                "Citation Check": cit_status,
                "Status": st_val,
            }
        )
    st.dataframe(table_data, use_container_width=True, hide_index=True)

    # Human Review, Edit & Bulk Approval
    answered_only = [r for r in filtered if r.get("answer_id")]
    if answered_only:
        col_rev, col_bulk = st.columns([1.4, 1])
        with col_rev:
            with st.container(border=True):
                st.subheader("Single Answer Inspection, Edit & Approval")
                chosen_qid = st.selectbox("Select Question ID", [r["question_id"] for r in answered_only])
                chosen = next(r for r in answered_only if r["question_id"] == chosen_qid)
                st.markdown(f"**Question:** {chosen['question_text']}")
                st.markdown(f"**Status:** {status_badge_html(chosen.get('answer_status') or 'UNKNOWN')}", unsafe_allow_html=True)
                st.markdown(f"**Citations:** `{chosen.get('source_reference') or 'None'}`")

                edited_text = st.text_area(
                    "Answer Text (Editable before lock)",
                    value=chosen.get("answer_text") or "",
                    height=110,
                    disabled=bool(chosen.get("is_locked")),
                )
                rc1, rc2 = st.columns(2)
                reviewer = rc1.text_input("Reviewer Name", value="Lead ESG Reviewer")
                rationale = rc2.text_input("Audit Rationale", value="Verified against primary citation.")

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
                if ac3.button("Flag Needs Review", disabled=bool(chosen.get("is_locked"))):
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
                if st.button("Bulk Approve Eligible", type="primary", use_container_width=True):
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
        use_container_width=True,
    )
    ex2.download_button(
        "Export Questionnaire (Excel .xlsx)",
        data=q_svc.export_answers_xlsx(selected_qnr_id),
        file_name=f"{selected_qnr_id}_answers.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )

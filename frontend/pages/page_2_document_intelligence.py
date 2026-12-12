"""Page 2: Document Intelligence — drag-and-drop preview, extraction progress, search & Evidence Viewer."""

from __future__ import annotations

import json
import streamlit as st

from core.config import Settings
from core.exceptions import EcoTraceError
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import paginate_items, render_kpi_card, render_page_header, status_badge_html
from frontend.components.workspace_context import (
    get_active_workspace,
    render_workspace_scope_banner,
    set_active_workspace,
)
from services.document_service import DocumentService
from services.evidence_service import EvidenceService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Document Intelligence & Provenance",
        "Upload PDF, Excel (.xlsx/.xlsm), and Word (.docx) disclosures with SHA-256 deduplication and page/cell inspection.",
        tag="UNIVERSAL EXTRACTION",
    )

    doc_svc = DocumentService(settings, repo)
    ev_svc = EvidenceService(repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Uploads default to this workspace; enter a new Company Name to start an isolated entity.")

    with st.container(border=True):
        st.subheader("Upload & Preview Documents")
        uploaded_files = st.file_uploader(
            "Drag and drop PDF, Excel, or Word files",
            type=["pdf", "xlsx", "xlsm", "docx"],
            accept_multiple_files=True,
            help=f"Maximum {settings.max_upload_mb} MB per file. Duplicate files are detected before extraction.",
        )

        if uploaded_files:
            preview_rows = []
            for up in uploaded_files:
                raw = up.getvalue()
                f_hash = compute_sha256_bytes(raw)
                dup = repo.get_document_by_hash(f_hash)
                preview_rows.append(
                    {
                        "Filename": up.name,
                        "Size (KB)": round(len(raw) / 1024, 1),
                        "SHA-256 (prefix)": f_hash[:12],
                        "Pre-Check": f"Duplicate of {dup['original_filename']}" if dup else "Ready to extract",
                    }
                )
            st.dataframe(preview_rows, use_container_width=True, hide_index=True)

        c1, c2, c3 = st.columns(3)
        company = c1.text_input("Company Name (optional)", value=active_company or "", placeholder="e.g., Infosys Limited")
        rep_year = c2.text_input("Reporting Year (optional)", placeholder="e.g., 2023")
        rep_period = c3.text_input("Reporting Period (optional)", value=active_period or "", placeholder="e.g., FY 2022-23")

        if st.button("Process & Extract Uploaded Files", type="primary"):
            if not uploaded_files:
                st.warning("Select at least one PDF, Excel, or Word file first.")
            else:
                prog = st.progress(0.0, text="Starting extraction...")
                total_f = len(uploaded_files)
                ingested_any = False
                for idx, up in enumerate(uploaded_files, start=1):
                    prog.progress((idx - 1) / total_f, text=f"Extracting {up.name} ({idx}/{total_f})...")
                    try:
                        summary = doc_svc.ingest_bytes(
                            up.name,
                            up.getvalue(),
                            company=company.strip() or None,
                            reporting_year=rep_year.strip() or None,
                            reporting_period=rep_period.strip() or None,
                        )
                        ingested_any = True
                        st.success(f"Ingested **{up.name}** (`{summary.extraction_status}`) — {summary.evidence_count} evidence record(s).")
                        for w in summary.warnings:
                            st.warning(f"{up.name}: {w}")
                    except EcoTraceError as exc:
                        st.error(f"{up.name}: {exc}")
                    prog.progress(idx / total_f, text=f"Completed {idx}/{total_f}")
                prog.empty()
                if ingested_any and company.strip():
                    set_active_workspace(
                        company.strip(),
                        rep_period.strip() or rep_year.strip() or None,
                    )

    docs = repo.list_documents(company=active_company, reporting_period=active_period)
    if not docs:
        st.info("No documents indexed yet. Upload files above or click 'Load Public Demo Dataset' on the Executive Dashboard.")
        return

    k1, k2, k3 = st.columns(3)
    with k1:
        render_kpi_card("Indexed Documents", len(docs))
    with k2:
        render_kpi_card("Clean Extractions", sum(1 for d in docs if d["extraction_status"] == "EXTRACTED"))
    with k3:
        render_kpi_card("Warnings / Unreadable", sum(1 for d in docs if d["extraction_status"] != "EXTRACTED"))

    st.subheader("Indexed Documents Directory")
    dc1, dc2, dc3 = st.columns([2, 1, 1])
    doc_search = dc1.text_input("Search Documents", placeholder="Filename, company, or document ID...")
    ext_filter = dc2.selectbox("File Type", ["All", ".pdf", ".xlsx", ".xlsm", ".docx"])
    st_filter = dc3.selectbox("Extraction Status", ["All", "EXTRACTED", "PARTIAL_WITH_WARNINGS", "EMPTY_OR_UNREADABLE", "FAILED"])

    filtered_docs = [
        d for d in docs
        if (ext_filter == "All" or d["file_extension"].lower() == ext_filter)
        and (st_filter == "All" or d["extraction_status"] == st_filter)
        and (
            not doc_search.strip()
            or doc_search.strip().lower() in f"{d['original_filename']} {d.get('company') or ''} {d['document_id']}".lower()
        )
    ]
    paged_docs, _, _ = paginate_items(filtered_docs, 10, "docs")
    st.dataframe(
        [
            {
                "Document ID": d["document_id"],
                "Filename": d["original_filename"],
                "Type": d["file_extension"],
                "Company": d.get("company") or "Unspecified",
                "Period": d.get("reporting_period") or d.get("reporting_year") or "-",
                "Status": d["extraction_status"],
                "Pages/Sheets": d.get("page_count") or 0,
                "Size (KB)": round(d["file_size_bytes"] / 1024, 1),
                "Hash": d["file_hash"][:12],
            }
            for d in paged_docs
        ],
        use_container_width=True,
        hide_index=True,
    )

    st.divider()
    st.subheader("Extracted Evidence & Source Provenance Viewer")
    ec1, ec2, ec3 = st.columns([2, 1.5, 1.5])
    ev_search = ec1.text_input("Search Evidence Text or Metric", placeholder="Scope 1, MWh, 8,593, Cell B2...")
    doc_options = {"All Documents": None, **{f"{d['original_filename']} ({d['document_id']})": d["document_id"] for d in docs}}
    sel_doc = ec2.selectbox("Filter by Document", list(doc_options.keys()))
    sel_cat = ec3.selectbox("ESG Category", ["All", "Environmental", "Social", "Governance", "General ESG"])

    views = ev_svc.list_evidence_views(
        document_id=doc_options[sel_doc],
        category=sel_cat,
        company=active_company,
        reporting_period=active_period,
        limit=2000,
    )
    if ev_search.strip():
        needle = ev_search.strip().lower()
        views = [
            v for v in views
            if needle in f"{v.metric_name or ''} {v.source_reference} {v.source_text} {v.value_raw or ''}".lower()
        ]

    if not views:
        st.info("No extracted evidence records match the current filters.")
        return

    left_col, right_col = st.columns([1.35, 1])
    with left_col:
        paged_views, _, _ = paginate_items(views, 15, "ev_list")
        st.dataframe(
            [
                {
                    "Evidence ID": v.evidence_id,
                    "Metric": v.metric_name or "Unclassified",
                    "Value": f"{v.value_raw or '-'} {v.unit or ''}".strip(),
                    "Source Reference": v.source_reference,
                    "Confidence": v.extraction_confidence,
                    "Method": v.extraction_method,
                }
                for v in paged_views
            ],
            use_container_width=True,
            hide_index=True,
        )

    with right_col:
        selected_ev_id = st.selectbox(
            "Select Evidence Record to Inspect",
            [v.evidence_id for v in views[:200]],
            format_func=lambda eid: next((f"{v.source_reference} [{v.evidence_id}]" for v in views if v.evidence_id == eid), eid),
        )
        detail = ev_svc.get_evidence_view(selected_ev_id)
        if detail:
            with st.container(border=True):
                st.markdown(f"**Source Citation:** `{detail.source_reference}`")
                st.markdown(status_badge_html("EXTRACTED" if not detail.is_duplicate else "DUPLICATE"), unsafe_allow_html=True)
                st.markdown(
                    f"**Metric:** {detail.metric_name or 'N/A'} ({detail.metric_category})  \n"
                    f"**Extracted Value:** `{detail.value_raw or 'N/A'}` `{detail.unit or ''}`  \n"
                    f"**Period:** `{detail.reporting_period or detail.reporting_year or 'Unspecified'}`  \n"
                    f"**Method:** `{detail.extraction_method}` · **Confidence:** `{detail.extraction_confidence}`"
                )
                st.text_area("Original Source Excerpt (Read-Only Untrusted Text)", detail.source_text, height=210, disabled=True)

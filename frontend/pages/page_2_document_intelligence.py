"""Page 2: Document Intelligence — multi-format ingestion, reprocessing, preview & Evidence Viewer."""

from __future__ import annotations

import json
import shutil
import streamlit as st

from core.config import Settings
from core.exceptions import EcoTraceError
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import (
    paginate_items,
    render_empty_state,
    render_kpi_card,
    render_page_header,
    status_badge_html,
)
from frontend.components.workspace_context import (
    get_active_workspace,
    render_workspace_scope_banner,
    set_active_workspace,
)
from services.document_service import DocumentService
from services.evidence_service import EvidenceService

_DOC_TYPES = [
    "Sustainability Report",
    "BRSR Filing",
    "Utility Invoice / Meter Log",
    "Governance Policy",
    "Audit Addendum",
    "Uploaded Document",
]


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "Document Intelligence & Provenance",
        "Upload PDF, Excel (.xlsx/.xlsm), and Word (.docx) disclosures with SHA-256 deduplication, metadata tagging, reprocessing, and page/cell inspection.",
        tag="UNIVERSAL EXTRACTION",
    )

    doc_svc = DocumentService(settings, repo)
    ev_svc = EvidenceService(repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Uploads default to this workspace; enter a new Company Name to start an isolated entity.")

    ocr_bin = shutil.which("tesseract")
    st.caption(
        f"OCR Adapter: {'Tesseract active (' + ocr_bin + ')' if ocr_bin else 'Tesseract not installed on host — scanned image-only PDF pages will be explicitly flagged UNREADABLE_SCANNED_PAGE.'}"
    )

    with st.container(border=True):
        st.subheader("Upload & Preview Documents")
        uploaded_files = st.file_uploader(
            "Drag and drop PDF, Excel, or Word files",
            type=["pdf", "xlsx", "xlsm", "docx"],
            accept_multiple_files=True,
            help=f"Maximum {settings.max_upload_mb} MB per file. Duplicate SHA-256 files are detected before extraction.",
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
                        "Type": f".{up.name.rsplit('.', 1)[-1].lower()}" if "." in up.name else "-",
                        "Size (KB)": round(len(raw) / 1024, 1),
                        "SHA-256 (prefix)": f_hash[:12],
                        "Duplicate Check": f"Duplicate of {dup['original_filename']} ({dup['document_id']})" if dup else "Ready to extract",
                    }
                )
            st.dataframe(preview_rows, width="stretch", hide_index=True)

        c1, c2, c3 = st.columns(3)
        company = c1.text_input("Company Name (optional)", value=active_company or "", placeholder="e.g., Infosys Limited")
        rep_year = c2.text_input("Reporting Year (optional)", placeholder="e.g., 2023")
        rep_period = c3.text_input("Reporting Period (optional)", value=active_period or "", placeholder="e.g., FY 2022-23")

        c4, c5, c6 = st.columns(3)
        doc_type = c4.selectbox("Document Type", _DOC_TYPES)
        facility_boundary = c5.text_input("Facility / Boundary (optional)", placeholder="e.g., Bengaluru Campus / Operational Control")
        source_url = c6.text_input("Original Source URL (optional)", placeholder="https://...")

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
                            source_type=doc_type.lower().replace(" ", "_"),
                            source_url=source_url.strip() or None,
                            facility=facility_boundary.strip() or None,
                            organisational_boundary=facility_boundary.strip() or None,
                            document_type=doc_type,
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
                    active_company, active_period = get_active_workspace()

    docs = repo.list_documents(company=active_company, reporting_period=active_period)
    if not docs:
        render_empty_state(
            "No Documents Indexed Yet",
            "Upload PDF, XLSX, XLSM, or DOCX files above, or click 'Load Public Demo Dataset' on the Executive Dashboard.",
        )
        return

    with db.transaction() as conn:
        ev_counts_by_doc = {
            r["document_id"]: int(r["cnt"])
            for r in conn.execute("SELECT document_id, COUNT(*) AS cnt FROM evidence GROUP BY document_id;").fetchall()
        }
        doc_audit_events = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM audit_events WHERE entity_type = 'document' ORDER BY created_at DESC LIMIT 200;"
            ).fetchall()
        ]

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_card("Indexed Documents", len(docs))
    with k2:
        render_kpi_card("Clean Extractions", sum(1 for d in docs if d["extraction_status"] == "EXTRACTED"))
    with k3:
        render_kpi_card("Warnings / Unreadable", sum(1 for d in docs if d["extraction_status"] != "EXTRACTED"))
    with k4:
        render_kpi_card("Total Evidence Rows", sum(ev_counts_by_doc.get(d["document_id"], 0) for d in docs))

    st.subheader("Uploaded Documents Directory")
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
                "Type": json.loads(d.get("metadata_json") or "{}").get("document_type") or d["file_extension"],
                "Company": d.get("company") or "Unspecified",
                "Period": d.get("reporting_period") or d.get("reporting_year") or "-",
                "Status": d["extraction_status"],
                "Pages/Sheets": d.get("page_count") or 0,
                "Evidence Records": ev_counts_by_doc.get(d["document_id"], 0),
                "Upload Timestamp": d["created_at"],
            }
            for d in paged_docs
        ],
        width="stretch",
        hide_index=True,
    )

    # Document Preview, Reprocessing & Error Details
    if filtered_docs:
        with st.expander("Document Preview, Error Details & Reprocessing", expanded=False):
            inspect_doc_id = st.selectbox(
                "Select Document to Inspect or Reprocess",
                [d["document_id"] for d in filtered_docs],
                format_func=lambda did: next(
                    (f"{d['original_filename']} ({d['document_id']}) [{d['extraction_status']}]" for d in filtered_docs if d["document_id"] == did),
                    did,
                ),
            )
            doc_row = next(d for d in filtered_docs if d["document_id"] == inspect_doc_id)
            doc_meta = json.loads(doc_row.get("metadata_json") or "{}")
            doc_events = [e for e in doc_audit_events if e.get("entity_id") == inspect_doc_id]
            doc_ev_preview = ev_svc.list_evidence_views(document_id=inspect_doc_id, limit=5)

            di1, di2 = st.columns([2, 1])
            with di1:
                st.markdown(
                    f"**Document ID:** `{doc_row['document_id']}` · **Hash:** `{doc_row['file_hash'][:16]}`  \n"
                    f"**Source URL:** {doc_row.get('source_url') or 'Local Upload'} · "
                    f"**Facility/Boundary:** `{doc_meta.get('facility') or doc_meta.get('organisational_boundary') or 'Unspecified'}`"
                )
                if doc_events:
                    latest_payload = json.loads(doc_events[0].get("payload_json") or "{}")
                    warnings_list = latest_payload.get("warnings") or []
                    if warnings_list:
                        for w in warnings_list:
                            st.warning(f"Extraction Note: {w}")
                    else:
                        st.caption("Extraction Errors / Warnings: None reported.")
                if doc_ev_preview:
                    preview_txt = "\n\n".join(f"[{v.source_reference}]\n{v.source_text}" for v in doc_ev_preview)
                    st.text_area("Extracted Content Preview (Top 5 Excerpts)", preview_txt, height=160, disabled=True)
            with di2:
                st.markdown(status_badge_html(doc_row["extraction_status"]), unsafe_allow_html=True)
                st.caption(f"Stored evidence records: {ev_counts_by_doc.get(inspect_doc_id, 0)}")
                if st.button("Reprocess Document", key=f"reproc_{inspect_doc_id}", width="stretch"):
                    try:
                        res_re = doc_svc.reprocess_document(inspect_doc_id)
                        st.success(f"Reprocessed (`{res_re.extraction_status}`) -> {res_re.evidence_count} evidence record(s).")
                        for w in res_re.warnings:
                            st.warning(w)
                        st.rerun()
                    except EcoTraceError as exc:
                        st.error(str(exc))

    st.divider()
    st.subheader("Extracted ESG Metrics & Source Provenance Viewer")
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
            if needle in f"{v.metric_name or ''} {v.source_reference} {v.source_text} {v.value_raw or ''} {v.facility or ''}".lower()
        ]

    if not views:
        st.info("No extracted evidence records match the current filters.")
        return

    paged_views, _, _ = paginate_items(views, 15, "ev_list")
    st.dataframe(
        [
            {
                "Evidence ID": v.evidence_id,
                "Metric": v.metric_name or "Unclassified",
                "Value": v.value_raw or "-",
                "Unit": v.unit or "-",
                "Reporting Year": v.reporting_year or v.reporting_period or "-",
                "Facility": v.facility or v.organisational_boundary or "-",
                "Source Document": v.source_document,
                "Page": str(v.page_number) if v.page_number is not None else "-",
                "Excel Sheet / Cell": f"{v.sheet_name} ! {v.cell_reference}" if v.sheet_name else (v.cell_reference or "-"),
                "Confidence": v.extraction_confidence,
                "Method": v.extraction_method,
            }
            for v in paged_views
        ],
        width="stretch",
        hide_index=True,
    )

    selected_ev_id = st.selectbox(
        "Inspect Full Source Text for Evidence Record",
        [v.evidence_id for v in views[:250]],
        format_func=lambda eid: next((f"{v.source_reference} [{v.evidence_id}]" for v in views if v.evidence_id == eid), eid),
    )
    detail = ev_svc.get_evidence_view(selected_ev_id)
    if detail:
        with st.container(border=True):
            st.markdown(f"**Source Citation:** `{detail.source_reference}`")
            st.markdown(status_badge_html("EXTRACTED" if not detail.is_duplicate else "DUPLICATE"), unsafe_allow_html=True)
            val_fmt = f"`{detail.value_raw}` `{detail.unit}`" if detail.value_raw and detail.unit else (f"`{detail.value_raw}`" if detail.value_raw else "`N/A`")
            st.markdown(
                f"**Metric:** {detail.metric_name or 'N/A'} ({detail.metric_category}) · "
                f"**Extracted Value:** {val_fmt} · "
                f"**Period:** `{detail.reporting_period or detail.reporting_year or 'Unspecified'}` · "
                f"**Facility:** `{detail.facility or detail.organisational_boundary or 'Unspecified'}` · "
                f"**Method:** `{detail.extraction_method}` (`conf={detail.extraction_confidence}`)"
            )
            st.text_area("Original Source Excerpt (Read-Only Untrusted Text)", detail.source_text, height=180, disabled=True)

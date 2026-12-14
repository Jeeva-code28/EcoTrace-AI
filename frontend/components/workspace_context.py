"""Shared active-workspace state, sidebar switcher, and reset controls for EcoTrace AI."""

from __future__ import annotations

import shutil
from pathlib import Path
import streamlit as st

from core.config import Settings
from core.security import escape_html
from database import EcoTraceRepository

ALL_WORKSPACES_LABEL = "All Workspaces"
ALL_PERIODS_LABEL = "All Periods"


def get_active_workspace() -> tuple[str | None, str | None]:
    """Return active (company, reporting_period) workspace tuple, or (None, None) for overview."""
    comp = st.session_state.get("active_company")
    per = st.session_state.get("active_period")
    return (str(comp).strip() if comp else None, str(per).strip() if per else None)


def set_active_workspace(company: str | None, reporting_period: str | None = None) -> None:
    """Update active assessment workspace context across all dashboard pages."""
    st.session_state["active_company"] = company.strip() if company and company.strip() else None
    st.session_state["active_period"] = (
        reporting_period.strip() if reporting_period and reporting_period.strip() else None
    )
    st.session_state["_ws_programmatic_sync"] = True


def _safe_remove_uploaded_files(settings: Settings, file_paths: list[str]) -> None:
    """Remove only files living under configured uploads_dir; never touch data/demo/."""
    uploads_root = settings.uploads_dir.resolve()
    for raw in file_paths:
        try:
            p = Path(raw).resolve()
            if p.exists() and p.is_file() and p.is_relative_to(uploads_root):
                p.unlink()
        except OSError:
            continue


def _clear_directory_preserve_gitkeep(directory: Path) -> None:
    """Delete files/subdirectories inside directory while keeping .gitkeep."""
    if not directory.exists():
        return
    for child in directory.iterdir():
        if child.name == ".gitkeep":
            continue
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()
        except OSError:
            continue


def render_workspace_scope_banner(extra_note: str | None = None) -> None:
    """Render a high-contrast active workspace banner at the top of operational pages."""
    company, period = get_active_workspace()
    scope_txt = f"{company} · {period or 'All Periods'}" if company else "All Entities (Combined Overview)"
    note_html = (
        f" <span style='color:#475569;font-weight:400;'>| {escape_html(extra_note)}</span>"
        if extra_note
        else ""
    )
    st.markdown(
        f"<div style='background:#FFFFFF;border:1px solid #CBD5E1;border-left:4px solid #176B4D;"
        f"border-radius:8px;padding:0.55rem 0.9rem;margin-bottom:0.85rem;font-size:0.86rem;color:#142542;'>"
        f"<strong>Active Workspace:</strong> {escape_html(scope_txt)}{note_html}</div>",
        unsafe_allow_html=True,
    )


def _list_workspaces_safe(repo: EcoTraceRepository) -> list[dict[str, str]]:
    """Fetch distinct workspaces via repo or direct SQLite fallback if submodules are mid-reload."""
    fn = getattr(repo, "list_workspace_entities", None)
    if callable(fn):
        return fn()
    with repo.db.transaction() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT
                TRIM(company) AS company,
                TRIM(COALESCE(NULLIF(reporting_period, ''), NULLIF(reporting_year, ''), '')) AS period
            FROM documents
            WHERE COALESCE(TRIM(company), '') != ''
            ORDER BY LOWER(company) ASC, period DESC;
            """
        ).fetchall()
    return [{"company": r["company"], "period": r["period"]} for r in rows]


def render_sidebar_workspace(settings: Settings, repo: EcoTraceRepository) -> tuple[str | None, str | None]:
    """Render sidebar workspace selector and safe reset controls."""
    workspaces = _list_workspaces_safe(repo)
    companies: list[str] = []
    for ws in workspaces:
        c = ws.get("company") or ""
        if c and c not in companies:
            companies.append(c)

    cur_company, cur_period = get_active_workspace()
    if cur_company and cur_company not in companies:
        cur_company = None
        cur_period = None
        st.session_state["active_company"] = None
        st.session_state["active_period"] = None

    comp_options = [ALL_WORKSPACES_LABEL] + companies
    prog_sync = bool(st.session_state.pop("_ws_programmatic_sync", False))
    if prog_sync or "sidebar_ws_entity" not in st.session_state or st.session_state.get("sidebar_ws_entity") not in comp_options:
        st.session_state["sidebar_ws_entity"] = cur_company if cur_company in comp_options else ALL_WORKSPACES_LABEL

    st.markdown(
        "<div style='font-size:0.78rem;font-weight:700;color:#8ED6A3;text-transform:uppercase;"
        "letter-spacing:0.05em;margin-bottom:0.3rem;'>Assessment Workspace</div>",
        unsafe_allow_html=True,
    )
    chosen_comp = st.selectbox(
        "Active Entity",
        comp_options,
        key="sidebar_ws_entity",
    )
    next_company = None if chosen_comp == ALL_WORKSPACES_LABEL else chosen_comp

    periods: list[str] = []
    for ws in workspaces:
        if next_company and (ws.get("company") or "").lower() != next_company.lower():
            continue
        p = ws.get("period") or ""
        if p and p not in periods:
            periods.append(p)

    per_options = [ALL_PERIODS_LABEL] + periods
    if cur_period not in per_options:
        cur_period = None
    if prog_sync or "sidebar_ws_period" not in st.session_state or st.session_state.get("sidebar_ws_period") not in per_options:
        st.session_state["sidebar_ws_period"] = cur_period if cur_period in per_options else ALL_PERIODS_LABEL
    chosen_per = st.selectbox(
        "Reporting Period",
        per_options,
        key="sidebar_ws_period",
    )
    next_period = None if chosen_per == ALL_PERIODS_LABEL else chosen_per
    st.session_state["active_company"] = next_company
    st.session_state["active_period"] = next_period

    with st.expander("Workspace Controls", expanded=False):
        if next_company:
            confirm_ent = st.checkbox(
                f"Confirm clear '{next_company}'",
                value=False,
                key="confirm_clear_entity_ws",
            )
            if st.button("Clear Active Entity", width="stretch", disabled=not confirm_ent):
                res = repo.delete_company_workspace(next_company, next_period)
                _safe_remove_uploaded_files(settings, res["removed_file_paths"])
                set_active_workspace(None, None)
                st.session_state.pop("last_report_files", None)
                st.success(f"Removed {res['deleted_documents']} doc(s) for {next_company}.")
                st.rerun()

        confirm_all = st.checkbox(
            "Confirm reset all session data",
            value=False,
            key="confirm_reset_all_ws",
        )
        if st.button("Start Fresh (Reset All Data)", width="stretch", disabled=not confirm_all):
            res = repo.reset_operational_workspace()
            _safe_remove_uploaded_files(settings, res["removed_file_paths"])
            _clear_directory_preserve_gitkeep(settings.uploads_dir)
            _clear_directory_preserve_gitkeep(settings.reports_dir)
            set_active_workspace(None, None)
            st.session_state.pop("last_report_files", None)
            st.success("Operational workspace cleared. Reference rules and emission factors preserved.")
            st.rerun()

    return next_company, next_period

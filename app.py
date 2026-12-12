"""EcoTrace AI — Streamlit Application Entrypoint (7-Page Enterprise ESG Platform)."""

from __future__ import annotations

import streamlit as st

from core.config import Settings, get_settings
from core.logging_config import configure_logging
from core.security import escape_html
from database import DatabaseManager, EcoTraceRepository
from frontend.components.workspace_context import render_sidebar_workspace
from frontend.pages import (
    page_1_executive_dashboard,
    page_2_document_intelligence,
    page_3_questionnaire_intelligence,
    page_4_agent_monitoring,
    page_5_calculation_centre,
    page_6_compliance_conflicts,
    page_7_audit_reporting,
)
from frontend.styles.theme import inject_theme_css

PAGES = {
    "📊  Executive Dashboard": page_1_executive_dashboard.render_page,
    "📄  Document Intelligence": page_2_document_intelligence.render_page,
    "📋  Questionnaire Intelligence": page_3_questionnaire_intelligence.render_page,
    "🤖  Agent Monitoring": page_4_agent_monitoring.render_page,
    "🧮  ESG Calculation Centre": page_5_calculation_centre.render_page,
    "⚖️  Compliance & Conflicts": page_6_compliance_conflicts.render_page,
    "📑  Audit & Reporting": page_7_audit_reporting.render_page,
}


def initialize_application(
    settings: Settings | None = None,
) -> tuple[Settings, DatabaseManager, EcoTraceRepository]:
    """Initialize directories, logging, and SQLite migrations cleanly."""
    cfg = settings or get_settings()
    cfg.ensure_runtime_directories()
    secret_val = cfg.get_gemini_secret_value()
    configure_logging(cfg.log_level, known_secrets=(secret_val,) if secret_val else ())
    db = DatabaseManager(cfg.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)
    return cfg, db, repo


def main() -> None:
    st.set_page_config(
        page_title="EcoTrace AI — Enterprise ESG Intelligence",
        page_icon="🌿",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_theme_css()
    cfg, db, repo = initialize_application()

    with st.sidebar:
        st.markdown(
            "<div style='padding:0.4rem 0 0.6rem 0;'>"
            "<div style='font-size:1.35rem;font-weight:800;color:#FFFFFF;letter-spacing:-0.02em;'>EcoTrace AI</div>"
            "<div style='font-size:0.78rem;color:#8ED6A3;'>Verifiable ESG Intelligence</div>"
            "</div>",
            unsafe_allow_html=True,
        )
        selected = st.radio("Platform Modules", list(PAGES.keys()), label_visibility="collapsed", key="nav_page")
        st.divider()
        active_comp, active_per = render_sidebar_workspace(cfg, repo)
        st.divider()
        llm_badge = f"Gemini ({cfg.gemini_model})" if cfg.llm_active else "Deterministic Local"
        ws_label = f"{active_comp} ({active_per or 'All Periods'})" if active_comp else "All Entities"
        st.markdown(
            f"<div style='font-size:0.76rem;color:#CBD5E1;line-height:1.6;'>"
            f"<strong>Workspace:</strong> {escape_html(ws_label)}<br>"
            f"<strong>Mode:</strong> {cfg.environment.title()}<br>"
            f"<strong>Reasoning:</strong> {llm_badge}<br>"
            f"<strong>Upload Limit:</strong> {cfg.max_upload_mb} MB / file<br>"
            f"<strong>Web Search:</strong> {'Enabled' if cfg.enable_web_search else 'Local Only'}"
            f"</div>",
            unsafe_allow_html=True,
        )

    PAGES[selected](cfg, db, repo)


if __name__ == "__main__":
    main()

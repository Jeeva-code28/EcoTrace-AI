"""Stage 6 integration tests exercising all 7 Streamlit pages via AppTest."""

from __future__ import annotations

from pathlib import Path
from streamlit.testing.v1 import AppTest


def test_all_seven_streamlit_pages_render_and_execute(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "ui_test.db"))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("ENABLE_LLM", "false")

    # Clear cached settings so tmp_path DATABASE_PATH takes effect
    from core.config import get_settings

    get_settings.cache_clear()

    app_path = Path(__file__).resolve().parents[2] / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=30)
    at.run()
    assert not at.exception

    # Page 1: click 'Load Public Demo Dataset'
    demo_buttons = [b for b in at.button if "Load Public Demo Dataset" in b.label]
    assert len(demo_buttons) == 1
    demo_buttons[0].click().run()
    assert not at.exception
    assert at.session_state["active_company"] == "Infosys (Public Demo)"
    assert at.sidebar.selectbox("sidebar_ws_entity").value == "Infosys (Public Demo)"

    # Navigate across all 7 pages via sidebar radio
    page_options = list(at.sidebar.radio("nav_page").options)
    for page_label in page_options:
        at.sidebar.radio("nav_page").set_value(page_label).run()
        assert not at.exception, f"Exception on page {page_label}: {at.exception}"

    # Verify Page 3 batch auto-fill button works cleanly
    q_page = next(opt for opt in page_options if "Questionnaire Intelligence" in opt)
    at.sidebar.radio("nav_page").set_value(q_page).run()
    q_btns = [b for b in at.button if "Run Questionnaire Auto-Fill" in b.label]
    assert len(q_btns) == 1
    q_btns[0].click().run()
    assert not at.exception

    # Verify Page 5 calculation button & reproducibility check work in UI
    calc_page = next(opt for opt in page_options if "ESG Calculation Centre" in opt)
    at.sidebar.radio("nav_page").set_value(calc_page).run()
    calc_btns = [b for b in at.button if "Calculate Emissions" in b.label]
    assert len(calc_btns) == 1
    calc_btns[0].click().run()
    assert not at.exception
    recheck_btns = [b for b in at.button if "Re-Run & Verify Reproducibility" in b.label]
    assert len(recheck_btns) == 1
    recheck_btns[0].click().run()
    assert not at.exception

    # Verify Page 6 compliance & conflict scan buttons work in UI
    comp_page = next(opt for opt in page_options if "Compliance & Conflicts" in opt)
    at.sidebar.radio("nav_page").set_value(comp_page).run()
    eval_btns = [b for b in at.button if "Evaluate Framework Compliance" in b.label]
    assert len(eval_btns) == 1
    eval_btns[0].click().run()
    assert not at.exception
    scan_btns = [b for b in at.button if "Scan Indexed Evidence" in b.label]
    assert len(scan_btns) == 1
    scan_btns[0].click().run()
    assert not at.exception

    # Verify Page 7 report generation button works in UI
    audit_page = next(opt for opt in page_options if "Audit & Reporting" in opt)
    at.sidebar.radio("nav_page").set_value(audit_page).run()
    rep_btns = [b for b in at.button if "Generate Final ESG Report" in b.label]
    assert len(rep_btns) == 1
    rep_btns[0].click().run()
    assert not at.exception

    from database import DatabaseManager, EcoTraceRepository
    db = DatabaseManager(tmp_path / "ui_test.db")
    repo = EcoTraceRepository(db)
    for d in repo.list_documents():
        Path(d["file_path"]).unlink(missing_ok=True)

    get_settings.cache_clear()

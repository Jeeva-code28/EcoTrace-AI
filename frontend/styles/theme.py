"""Enterprise SaaS CSS design system for EcoTrace AI (light surfaces, high contrast, consistent buttons)."""

from __future__ import annotations

import streamlit as st

PALETTE = {
    "navy": "#142542",
    "navy_soft": "#1E355E",
    "forest": "#176B4D",
    "forest_hover": "#12553D",
    "soft_green": "#8ED6A3",
    "mint_bg": "#ECF7F0",
    "off_white": "#F7F9F7",
    "surface": "#FFFFFF",
    "border": "#DCE4E0",
    "light_grey": "#E8ECEA",
    "text_primary": "#142542",
    "text_secondary": "#334155",
    "text_muted": "#526273",
}


def inject_theme_css() -> None:
    """Inject consistent enterprise CSS fixing dark inputs, faint labels, header bar, and button styles."""
    st.markdown(
        f"""
        <style>
        /* Force light-mode enterprise canvas and typography */
        html, body, [data-testid="stAppViewContainer"], .stApp {{
            background-color: {PALETTE["off_white"]} !important;
            color: {PALETTE["text_primary"]} !important;
            font-family: "Inter", "Segoe UI", -apple-system, BlinkMacSystemFont, sans-serif;
        }}

        /* Clean transparent/light header instead of dark empty top bar */
        header[data-testid="stHeader"] {{
            background-color: {PALETTE["off_white"]} !important;
            border-bottom: 1px solid {PALETTE["border"]};
        }}
        header[data-testid="stHeader"] * {{
            color: {PALETTE["navy"]} !important;
        }}
        .block-container {{
            padding-top: 1.5rem !important;
            padding-bottom: 2.5rem !important;
            max-width: 1380px;
        }}

        /* Sidebar: Deep Navy with crisp spacing and active state */
        section[data-testid="stSidebar"] {{
            background-color: {PALETTE["navy"]} !important;
            border-right: 1px solid #0E1A30;
        }}
        section[data-testid="stSidebar"] * {{
            color: #F1F5F9 !important;
        }}
        section[data-testid="stSidebar"] .stRadio > div[role="radiogroup"] {{
            gap: 0.35rem;
        }}
        section[data-testid="stSidebar"] .stRadio label {{
            padding: 0.52rem 0.75rem;
            border-radius: 8px;
            transition: background-color 0.15s ease;
            font-weight: 500;
            font-size: 0.92rem;
        }}
        section[data-testid="stSidebar"] .stRadio label:hover {{
            background-color: {PALETTE["navy_soft"]};
            color: {PALETTE["soft_green"]} !important;
        }}
        section[data-testid="stSidebar"] .stRadio label:has(input:checked) {{
            background-color: {PALETTE["forest"]} !important;
            color: #FFFFFF !important;
            border-left: 3px solid {PALETTE["soft_green"]};
            font-weight: 600;
        }}

        /* Typography & readable labels (main canvas only, preserve sidebar contrast) */
        [data-testid="stMain"] h1, [data-testid="stMain"] h2, [data-testid="stMain"] h3, [data-testid="stMain"] h4 {{
            color: {PALETTE["navy"]} !important;
            font-weight: 700;
            letter-spacing: -0.015em;
        }}
        [data-testid="stMain"] label,
        [data-testid="stMain"] [data-testid="stWidgetLabel"] p,
        [data-testid="stMain"] [data-testid="stWidgetLabel"] span {{
            color: {PALETTE["text_primary"]} !important;
            font-weight: 600 !important;
            font-size: 0.85rem !important;
            opacity: 1 !important;
        }}
        [data-testid="stMain"] .stCaption,
        [data-testid="stMain"] [data-testid="stCaptionContainer"] p {{
            color: {PALETTE["text_secondary"]} !important;
            opacity: 1 !important;
        }}

        /* Sidebar controls: crisp light text on deep navy surfaces */
        section[data-testid="stSidebar"] label,
        section[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p,
        section[data-testid="stSidebar"] [data-testid="stWidgetLabel"] span {{
            color: #E2E8F0 !important;
            font-weight: 600 !important;
            font-size: 0.84rem !important;
            opacity: 1 !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stSelectbox"] input,
        section[data-testid="stSidebar"] [data-testid="stSelectbox"] [role="combobox"],
        section[data-testid="stSidebar"] [data-testid="stSelectbox"] [role="combobox"] *,
        section[data-testid="stSidebar"] [data-testid="stSelectbox"] div:has(input) * {{
            color: {PALETTE["navy"]} !important;
            -webkit-text-fill-color: {PALETTE["navy"]} !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stSelectbox"] svg {{
            color: {PALETTE["navy"]} !important;
            fill: currentColor !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stSelectbox"] [data-testid="stWidgetLabel"],
        section[data-testid="stSidebar"] [data-testid="stSelectbox"] [data-testid="stWidgetLabel"] * {{
            color: #E2E8F0 !important;
            -webkit-text-fill-color: #E2E8F0 !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stExpander"],
        section[data-testid="stSidebar"] [data-testid="stExpander"] details {{
            background-color: #192E52 !important;
            border: 1px solid #35507A !important;
            border-radius: 8px !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stExpander"] summary,
        section[data-testid="stSidebar"] [data-testid="stExpander"] summary:hover,
        section[data-testid="stSidebar"] [data-baseweb="expander"] summary:focus,
        section[data-testid="stSidebar"] details summary:hover,
        section[data-testid="stSidebar"] details summary:focus,
        section[data-testid="stSidebar"] details[open] > summary,
        section[data-testid="stSidebar"] details[open] > summary:hover,
        section[data-testid="stSidebar"] details[open] > summary:focus {{
            background-color: #192E52 !important;
            color: #F8FAFC !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stExpander"] summary *,
        section[data-testid="stSidebar"] [data-testid="stExpander"] summary svg {{
            color: #F8FAFC !important;
            fill: #F8FAFC !important;
        }}
        section[data-testid="stSidebar"] button[kind="secondary"],
        section[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"] {{
            background-color: {PALETTE["navy_soft"]} !important;
            border: 1px solid #4A6A9C !important;
            color: #FFFFFF !important;
        }}
        section[data-testid="stSidebar"] button[kind="secondary"]:hover,
        section[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"]:hover {{
            background-color: {PALETTE["forest"]} !important;
            border-color: {PALETTE["soft_green"]} !important;
            color: #FFFFFF !important;
        }}

        /* Force clean white/light surfaces on main-area inputs & dropdown menus */
        [data-testid="stMain"] input,
        [data-testid="stMain"] textarea,
        [data-testid="stMain"] [data-baseweb="input"] > div,
        [data-testid="stMain"] [data-baseweb="base-input"] > div,
        [data-testid="stMain"] [data-baseweb="select"] > div,
        [data-testid="stMain"] [data-testid="stNumberInput"] > div,
        [data-testid="stMain"] [data-testid="stTextInput"] > div > div,
        [data-testid="stMain"] [data-testid="stTextArea"] textarea {{
            background-color: {PALETTE["surface"]} !important;
            color: {PALETTE["text_primary"]} !important;
            border-color: {PALETTE["border"]} !important;
            border-radius: 8px !important;
        }}
        [data-testid="stMain"] input::placeholder,
        [data-testid="stMain"] textarea::placeholder {{
            color: {PALETTE["text_muted"]} !important;
            opacity: 0.9 !important;
        }}
        [data-baseweb="popover"] ul, [data-baseweb="menu"], [data-baseweb="menu"] li {{
            background-color: {PALETTE["surface"]} !important;
            color: {PALETTE["text_primary"]} !important;
        }}
        [data-baseweb="menu"] li:hover {{
            background-color: {PALETTE["mint_bg"]} !important;
        }}

        /* File uploader dropzone clean light surface */
        [data-testid="stFileUploaderDropzone"] {{
            background-color: {PALETTE["surface"]} !important;
            border: 1.5px dashed {PALETTE["forest"]} !important;
            border-radius: 10px !important;
            color: {PALETTE["text_primary"]} !important;
        }}
        [data-testid="stFileUploaderDropzone"] * {{
            color: {PALETTE["text_primary"]} !important;
        }}

        /* Consistent button styling (Forest Green primary, crisp bordered secondary) */
        button[kind="primary"],
        [data-testid="stBaseButton-primary"],
        [data-testid="stFormSubmitButton"] button[kind="primary"] {{
            background-color: {PALETTE["forest"]} !important;
            border: 1px solid {PALETTE["forest"]} !important;
            color: #FFFFFF !important;
            border-radius: 8px !important;
            font-weight: 600 !important;
            box-shadow: 0 1px 2px rgba(20,37,66,0.08);
        }}
        button[kind="primary"]:hover,
        [data-testid="stBaseButton-primary"]:hover {{
            background-color: {PALETTE["forest_hover"]} !important;
            border-color: {PALETTE["forest_hover"]} !important;
        }}
        button[kind="secondary"],
        [data-testid="stBaseButton-secondary"],
        [data-testid="stDownloadButton"] button {{
            background-color: {PALETTE["surface"]} !important;
            border: 1px solid {PALETTE["border"]} !important;
            color: {PALETTE["navy"]} !important;
            border-radius: 8px !important;
            font-weight: 600 !important;
        }}
        button[kind="secondary"]:hover,
        [data-testid="stBaseButton-secondary"]:hover,
        [data-testid="stDownloadButton"] button:hover {{
            border-color: {PALETTE["forest"]} !important;
            color: {PALETTE["forest"]} !important;
            background-color: {PALETTE["mint_bg"]} !important;
        }}

        /* Tabs & Expanders */
        .stTabs [data-baseweb="tab-list"] {{
            gap: 0.4rem;
            border-bottom: 1px solid {PALETTE["border"]};
        }}
        .stTabs [data-baseweb="tab"] {{
            background-color: transparent !important;
            color: {PALETTE["text_secondary"]} !important;
            font-weight: 600;
            padding: 0.5rem 0.9rem;
        }}
        .stTabs [aria-selected="true"] {{
            color: {PALETTE["forest"]} !important;
            border-bottom: 2px solid {PALETTE["forest"]} !important;
        }}
        [data-testid="stExpander"] {{
            background-color: {PALETTE["surface"]} !important;
            border: 1px solid {PALETTE["border"]} !important;
            border-radius: 10px !important;
        }}

        /* Enterprise Cards & Banner */
        .eco-banner {{
            background: linear-gradient(125deg, {PALETTE["navy"]} 0%, {PALETTE["forest"]} 100%);
            color: #FFFFFF;
            padding: 1.25rem 1.5rem;
            border-radius: 12px;
            margin-bottom: 1.25rem;
            border-left: 5px solid {PALETTE["soft_green"]};
            box-shadow: 0 2px 8px rgba(20, 37, 66, 0.10);
        }}
        .eco-banner h2 {{
            color: #FFFFFF !important;
            margin: 0 0 0.25rem 0;
            font-size: 1.45rem;
        }}
        .eco-banner p {{
            color: #E2E8F0 !important;
            margin: 0;
            font-size: 0.92rem;
        }}
        .eco-card {{
            background-color: {PALETTE["surface"]};
            border: 1px solid {PALETTE["border"]};
            border-radius: 10px;
            padding: 0.9rem 1.05rem;
            margin-bottom: 0.85rem;
            min-height: 112px;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            box-shadow: 0 1px 3px rgba(20, 37, 66, 0.04);
        }}
        .eco-kpi-label {{
            font-size: 0.72rem;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: {PALETTE["text_muted"]};
            font-weight: 700;
        }}
        .eco-kpi-value {{
            font-size: 1.38rem;
            font-weight: 700;
            color: {PALETTE["navy"]};
            margin-top: 0.22rem;
            line-height: 1.22;
            word-break: break-word;
        }}
        .eco-kpi-sub {{
            font-size: 0.78rem;
            color: {PALETTE["text_secondary"]};
            margin-top: 0.28rem;
        }}
        .eco-badge {{
            display: inline-block;
            padding: 0.18rem 0.6rem;
            border-radius: 999px;
            font-size: 0.74rem;
            font-weight: 600;
            border: 1px solid {PALETTE["border"]};
            background-color: {PALETTE["off_white"]};
            color: {PALETTE["navy"]};
        }}
        .eco-badge-ok {{
            background-color: #E3F5EA;
            color: {PALETTE["forest"]};
            border-color: {PALETTE["soft_green"]};
        }}
        .eco-badge-warn {{
            background-color: #FEF3C7;
            color: #92400E;
            border-color: #FCD34D;
        }}
        .eco-badge-err {{
            background-color: #FEE2E2;
            color: #991B1B;
            border-color: #FCA5A5;
        }}
        .eco-dag-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 0.55rem;
            margin: 0.75rem 0 1rem 0;
        }}
        .eco-dag-node {{
            background: {PALETTE["surface"]};
            border: 1px solid {PALETTE["border"]};
            border-radius: 8px;
            padding: 0.55rem 0.7rem;
            font-size: 0.8rem;
        }}
        .eco-stepper {{
            display: grid;
            grid-template-columns: repeat(7, minmax(95px, 1fr));
            gap: 0.45rem;
            margin: 0.4rem 0 1rem 0;
        }}
        .eco-step {{
            background: {PALETTE["surface"]};
            border: 1px solid {PALETTE["border"]};
            border-top: 3px solid {PALETTE["light_grey"]};
            border-radius: 8px;
            padding: 0.48rem 0.6rem;
            font-size: 0.74rem;
            color: {PALETTE["text_secondary"]};
        }}
        .eco-step-done {{
            background: {PALETTE["mint_bg"]};
            border-color: {PALETTE["soft_green"]};
            border-top: 3px solid {PALETTE["forest"]};
            color: {PALETTE["navy"]};
        }}
        .eco-step-title {{
            font-weight: 700;
            font-size: 0.74rem;
            letter-spacing: 0.03em;
            color: {PALETTE["navy"]};
        }}
        .eco-step-meta {{
            font-size: 0.70rem;
            color: {PALETTE["text_secondary"]};
            margin-top: 0.12rem;
        }}
        .eco-empty {{
            background: {PALETTE["surface"]};
            border: 1px dashed {PALETTE["border"]};
            border-radius: 10px;
            padding: 1rem 1.15rem;
            color: {PALETTE["text_secondary"]};
            margin: 0.4rem 0 0.8rem 0;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )

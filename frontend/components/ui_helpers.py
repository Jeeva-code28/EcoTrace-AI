"""Shared enterprise UI helper components for EcoTrace AI."""

from __future__ import annotations

import streamlit as st

from core.security import escape_html


def render_page_header(title: str, subtitle: str, tag: str | None = None) -> None:
    """Render styled EcoTrace AI top page banner with optional environment/module tag."""
    tag_html = (
        f"<span style='display:inline-block;background:rgba(142,214,163,0.22);color:#8ED6A3;"
        f"padding:0.15rem 0.55rem;border-radius:999px;font-size:0.74rem;font-weight:700;"
        f"margin-bottom:0.45rem;letter-spacing:0.04em;'>{escape_html(tag)}</span>"
        if tag
        else ""
    )
    st.markdown(
        f"""
        <div class="eco-banner">
            {tag_html}
            <h2>{escape_html(title)}</h2>
            <p>{escape_html(subtitle)}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_card(
    label: str,
    value: str | int | float,
    caption: str | None = None,
    accent: str | None = None,
) -> None:
    """Render a clean bordered enterprise KPI card."""
    border_style = f"border-top: 3px solid {accent};" if accent else ""
    cap_html = f"<div class='eco-kpi-sub'>{escape_html(caption)}</div>" if caption else ""
    st.markdown(
        f"""
        <div class="eco-card" style="{border_style}">
            <div class="eco-kpi-label">{escape_html(label)}</div>
            <div class="eco-kpi-value">{escape_html(value)}</div>
            {cap_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def status_badge_html(status: str) -> str:
    """Return HTML pill badge for ESG / workflow status."""
    up = (status or "UNKNOWN").upper()
    if up in {"VERIFIED", "DISCLOSED", "COMPLETED", "CALCULATED", "RESOLVED", "APPROVED", "EXTRACTED", "PASS"}:
        cls = "eco-badge eco-badge-ok"
    elif up in {
        "FAILED",
        "POTENTIAL_NON_COMPLIANCE",
        "OPEN",
        "VALUE_CONFLICT",
        "CONFLICT_DETECTED",
        "EMPTY_OR_UNREADABLE",
        "FAIL",
        "HIGH",
    }:
        cls = "eco-badge eco-badge-err"
    else:
        cls = "eco-badge eco-badge-warn"
    return f"<span class='{cls}'>{escape_html(up)}</span>"


def render_workflow_stepper(steps: list[tuple[str, bool, str]]) -> None:
    """Render compact 7-stage ESG analyst progress stepper (UPLOAD -> ... -> EXPORT)."""
    cards = []
    for idx, (label, is_done, meta) in enumerate(steps, start=1):
        cls = "eco-step eco-step-done" if is_done else "eco-step"
        tick = "✓ " if is_done else f"{idx}. "
        cards.append(
            f"<div class='{cls}'>"
            f"<div class='eco-step-title'>{escape_html(tick + label)}</div>"
            f"<div class='eco-step-meta'>{escape_html(meta)}</div>"
            f"</div>"
        )
    st.markdown(f"<div class='eco-stepper'>{''.join(cards)}</div>", unsafe_allow_html=True)


def render_empty_state(title: str, guidance: str) -> None:
    """Render structured high-contrast empty state card."""
    st.markdown(
        f"<div class='eco-empty'>"
        f"<div style='font-weight:700;color:#142542;margin-bottom:0.2rem;'>{escape_html(title)}</div>"
        f"<div style='font-size:0.85rem;color:#334155;'>{escape_html(guidance)}</div>"
        f"</div>",
        unsafe_allow_html=True,
    )


def paginate_items(items: list, page_size: int, key_prefix: str) -> tuple[list, int, int]:
    """Render compact pagination controls and return (sliced_items, current_page, total_pages)."""
    total = len(items)
    total_pages = max(1, (total + page_size - 1) // page_size)
    if total_pages <= 1:
        return items, 1, 1
    c1, c2, _ = st.columns([1.4, 2.2, 4])
    page_num = c1.number_input(
        "Page",
        min_value=1,
        max_value=total_pages,
        value=1,
        step=1,
        key=f"{key_prefix}_page",
    )
    c2.caption(f"Page {int(page_num)} of {total_pages} ({total} total records)")
    start = (int(page_num) - 1) * page_size
    return items[start : start + page_size], int(page_num), total_pages

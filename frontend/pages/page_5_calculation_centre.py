"""Page 5: ESG Calculation Centre — Scope 1, 2 (Location/Market), Scope 3 Decimal engine & intensity."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import altair as alt
import pandas as pd
import streamlit as st

from core.config import Settings
from core.exceptions import EcoTraceError
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import paginate_items, render_empty_state, render_kpi_card, render_page_header
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from frontend.styles.theme import PALETTE
from services.calculation_service import CalculationService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "ESG Emissions Calculation Centre",
        "Deterministic Python Decimal emissions engine with Scope 2 location/market separation, unit conversion lineage, emission factor registry, and reproducibility verification.",
        tag="DETERMINISTIC DECIMAL ENGINE",
    )

    calc_svc = CalculationService(db, repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Calculations shown and created here attach cleanly to the active entity.")
    factors = calc_svc.list_factors()
    calcs = calc_svc.list_calculations(company=active_company)

    scope1_total = Decimal("0")
    scope2_loc_total = Decimal("0")
    scope2_mkt_total = Decimal("0")
    scope3_total = Decimal("0")
    for c in calcs:
        if c["status"] != "CALCULATED" or c.get("output_tco2e") is None:
            continue
        val = Decimal(str(c["output_tco2e"]))
        sc = c["scope"]
        meth = (c.get("methodology") or "").lower()
        if sc == "Scope 1":
            scope1_total += val
        elif sc == "Scope 2":
            if meth == "market-based":
                scope2_mkt_total += val
            else:
                scope2_loc_total += val
        elif sc == "Scope 3":
            scope3_total += val

    # Optional user-supplied denominator for transparent Decimal Emissions Intensity
    with st.expander("Optional: Compute Scope 1 + 2 Emissions Intensity (Decimal)", expanded=False):
        ic1, ic2 = st.columns([1.2, 1.8])
        denom_raw = ic1.text_input("Denominator Value (e.g., Revenue or FTE, blank = NOT EVALUATED)", value="")
        denom_unit = ic2.text_input("Denominator Unit", value="INR Crore")

    intensity_display = "NOT EVALUATED"
    intensity_cap = "Provide verified denominator above"
    if denom_raw.strip():
        try:
            d_val = Decimal(denom_raw.replace(",", "").strip())
            if d_val > 0:
                s12 = scope1_total + scope2_loc_total
                intensity_val = (s12 / d_val).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                intensity_display = f"{intensity_val:,.4f}"
                intensity_cap = f"tCO2e / {denom_unit.strip() or 'unit'} (Scope 1 + 2 Loc)"
            else:
                intensity_cap = "Denominator must be > 0"
        except InvalidOperation:
            intensity_cap = "Invalid numeric denominator"

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    with k1:
        render_kpi_card("Scope 1 Emissions", f"{scope1_total:,.4f} tCO2e", "Direct combustion & fleet", PALETTE["navy"])
    with k2:
        render_kpi_card("Scope 2 Location", f"{scope2_loc_total:,.4f} tCO2e", "Grid average emission factor", PALETTE["forest"])
    with k3:
        render_kpi_card("Scope 2 Market", f"{scope2_mkt_total:,.4f} tCO2e", "Contractual instruments only", "#0D9488")
    with k4:
        render_kpi_card("Scope 3 Emissions", f"{scope3_total:,.4f} tCO2e", "Supported value chain", "#3B82F6")
    with k5:
        render_kpi_card("Emissions Intensity", intensity_display, intensity_cap)
    with k6:
        render_kpi_card("Logged Calculations", len(calcs), f"{sum(1 for c in calcs if c['status']=='CALCULATED')} verified runs")

    col_form, col_chart = st.columns([1.3, 1])
    with col_form:
        with st.container(border=True):
            st.subheader("Run New Emissions Calculation")
            p5_flash = st.session_state.pop("p5_flash_msg", None)
            if p5_flash:
                lvl, msg = p5_flash
                if lvl == "success":
                    st.success(msg)
                else:
                    st.warning(msg)
            factor_options = {
                f"{f['factor_code']} — {f['scope']} | {f['activity_name']} ({f['factor_value']} {f['factor_unit']})": f
                for f in factors
            }
            factor_options["Missing Factor Simulation (INSUFFICIENT_FACTOR_DATA)"] = None

            chosen_label = st.selectbox("Reference Emission Factor", list(factor_options.keys()), key="calc_factor_sel")
            chosen_f = factor_options[chosen_label]
            default_unit = str(chosen_f["activity_unit"]) if chosen_f else "MWh"
            unit_key = f"calc_unit_{chosen_f['factor_code'] if chosen_f else 'missing'}"

            with st.form("calc_form"):
                c1, c2, c3 = st.columns(3)
                act_value = c1.text_input("Activity Value", value="12000")
                act_unit = c2.text_input("Activity Unit", value=default_unit, key=unit_key, help="MWh, kWh, GJ, litres, KL, passenger-km, kg, tonnes")
                methodology = c3.selectbox("Methodology", ["location-based", "market-based", "activity-based"])

                c4, c5, c6, c7 = st.columns(4)
                facility = c4.text_input("Facility (optional)", value="Corporate Campus")
                boundary = c5.text_input("Organisational Boundary", value="Operational Control")
                rep_year = c6.text_input("Reporting Year", value=active_period or "2024")
                contractual = c7.text_input("Contractual Instrument", value="", help="Required for Scope 2 market-based")
                calc_company = st.text_input(
                    "Entity / Company (blank = Unscoped)",
                    value=active_company or "",
                    placeholder="Select Active Entity in sidebar or enter entity name",
                )
                run_btn = st.form_submit_button("Calculate Emissions (Decimal)", type="primary")

            if run_btn:
                try:
                    rec = calc_svc.run_calculation(
                        scope=chosen_f["scope"] if chosen_f else "Scope 1",
                        activity_name=chosen_f["activity_name"] if chosen_f else "Unlisted Fuel Source",
                        activity_value=act_value,
                        activity_unit=act_unit,
                        factor_code=chosen_f["factor_code"] if chosen_f else None,
                        methodology=methodology,
                        company=calc_company.strip() or None,
                        facility=facility.strip() or None,
                        organisational_boundary=boundary.strip() or None,
                        reporting_year=rep_year.strip() or None,
                        contractual_instrument=contractual.strip() or None,
                    )
                    if rec.status == "CALCULATED":
                        st.session_state["p5_flash_msg"] = ("success", f"Calculated: **{rec.output_tco2e} tCO2e** (`{rec.formula}`)")
                    else:
                        st.session_state["p5_flash_msg"] = ("warning", f"Status `{rec.status}`: {rec.formula}")
                    st.rerun()
                except EcoTraceError as exc:
                    st.error(str(exc))

    with col_chart:
        with st.container(border=True):
            st.subheader("Scope-Wise Emissions Breakdown")
            chart_rows = [
                {"Category": "Scope 1", "tCO2e": float(scope1_total)},
                {"Category": "Scope 2 (Location)", "tCO2e": float(scope2_loc_total)},
                {"Category": "Scope 2 (Market)", "tCO2e": float(scope2_mkt_total)},
                {"Category": "Scope 3", "tCO2e": float(scope3_total)},
            ]
            if any(r["tCO2e"] > 0 for r in chart_rows):
                df_chart = pd.DataFrame(chart_rows)
                chart = (
                    alt.Chart(df_chart)
                    .mark_bar(cornerRadiusTopLeft=6, cornerRadiusTopRight=6)
                    .encode(
                        x=alt.X("Category:N", title=None),
                        y=alt.Y("tCO2e:Q", title="Emissions (tCO2e)"),
                        color=alt.Color(
                            "Category:N",
                            scale=alt.Scale(
                                domain=["Scope 1", "Scope 2 (Location)", "Scope 2 (Market)", "Scope 3"],
                                range=[PALETTE["navy"], PALETTE["forest"], "#0D9488", "#3B82F6"],
                            ),
                            legend=None,
                        ),
                        tooltip=["Category", alt.Tooltip("tCO2e:Q", format=",.4f")],
                    )
                    .properties(height=285)
                )
                st.altair_chart(chart, width="stretch")
            else:
                render_empty_state(
                    "No Emissions Calculated Yet",
                    "Submit a calculation on the left to visualize Scope 1, Scope 2 (Location & Market), and Scope 3 results.",
                )

    if calcs:
        st.divider()
        st.subheader("Calculation History & Complete Formula Lineage")
        paged_calcs, _, _ = paginate_items(calcs, 15, "calc_hist")
        st.dataframe(
            [
                {
                    "ID": c["calculation_id"],
                    "Scope": f"{c['scope']} ({c['methodology']})",
                    "Activity Category": c["activity_name"],
                    "Activity Data": c["activity_value"],
                    "Original Unit": c["original_unit"],
                    "Converted": f"{c['converted_value']} {c['converted_unit']}",
                    "Emission Factor": c.get("emission_factor_value") or "N/A",
                    "Factor Source": c.get("factor_source") or "N/A",
                    "Factor Version": c.get("factor_version") or "N/A",
                    "Formula": c["formula"],
                    "Output (tCO2e)": c.get("output_tco2e") or "N/A",
                    "Reporting Year": c.get("reporting_year") or "-",
                    "Facility": c.get("facility") or "-",
                    "Organisational Boundary": c.get("organisational_boundary") or "-",
                    "Status": c["status"],
                }
                for c in paged_calcs
            ],
            width="stretch",
            hide_index=True,
        )

        selected_cid = st.selectbox(
            "Verify Reproducibility for Logged Calculation",
            [c["calculation_id"] for c in calcs],
            format_func=lambda cid: next(
                (f"{c['calculation_id']} — {c['scope']} {c['activity_name']} ({c.get('output_tco2e') or 'N/A'} tCO2e)" for c in calcs if c["calculation_id"] == cid),
                cid,
            ),
        )
        sel_c = next(c for c in calcs if c["calculation_id"] == selected_cid)
        with st.container(border=True):
            st.markdown(
                f"**Formula:** `{sel_c['formula']}`  \n"
                f"**Conversion:** `{sel_c['activity_value']} {sel_c['original_unit']}` → `{sel_c['converted_value']} {sel_c['converted_unit']}`  \n"
                f"**Factor Reference:** {sel_c.get('factor_source') or 'N/A'} | Version `{sel_c.get('factor_version') or 'N/A'}` · "
                f"**Facility / Boundary:** `{sel_c.get('facility') or '-'}` / `{sel_c.get('organisational_boundary') or '-'}`"
            )
            if st.button("Re-Run & Verify Reproducibility"):
                factor_row = next((f for f in factors if f["factor_id"] == sel_c.get("factor_id")), None) if sel_c.get("factor_id") else None
                try:
                    recheck = calc_svc.calculator.calculate(
                        scope=sel_c["scope"],
                        activity_name=sel_c["activity_name"],
                        activity_value=sel_c["activity_value"],
                        activity_unit=sel_c["original_unit"],
                        factor_code=factor_row["factor_code"] if factor_row else None,
                        methodology=sel_c["methodology"],
                        organisational_boundary=sel_c.get("organisational_boundary"),
                        reporting_year=sel_c.get("reporting_year"),
                        contractual_instrument="recheck" if sel_c["methodology"] == "market-based" and sel_c["status"] == "CALCULATED" else None,
                    )
                    if recheck.status == sel_c["status"] and recheck.output_tco2e == sel_c.get("output_tco2e"):
                        if recheck.status == "CALCULATED":
                            st.success(f"Reproducibility verified: exact Decimal match (`{recheck.output_tco2e} tCO2e`).")
                        else:
                            st.info(f"Reproducibility verified: consistent status `{recheck.status}` (`{recheck.formula}`).")
                    else:
                        st.error(
                            f"Mismatch detected: original=({sel_c['status']}, {sel_c.get('output_tco2e')}), "
                            f"recomputed=({recheck.status}, {recheck.output_tco2e})"
                        )
                except EcoTraceError as exc:
                    st.error(f"Reproducibility check failed: {exc}")

    with st.expander("Documented Reference Emission Factors Repository"):
        st.dataframe(
            [
                {
                    "Code": f["factor_code"],
                    "Scope": f["scope"],
                    "Activity Category": f["activity_name"],
                    "Factor": f"{f['factor_value']} {f['factor_unit']}",
                    "Region": f["region"],
                    "Valid Year": f.get("valid_year") or "-",
                    "Version": f["version"],
                    "Source": f["source_name"],
                    "Reference URL": f["source_url"],
                }
                for f in factors
            ],
            width="stretch",
            hide_index=True,
        )

"""Page 5: ESG Calculation Centre — Scope 1/2/3 Decimal engine, unit conversion lineage & reproducibility."""

from __future__ import annotations

from decimal import Decimal
import altair as alt
import pandas as pd
import streamlit as st

from core.config import Settings
from core.exceptions import EcoTraceError
from database import DatabaseManager, EcoTraceRepository
from frontend.components.ui_helpers import paginate_items, render_kpi_card, render_page_header
from frontend.components.workspace_context import get_active_workspace, render_workspace_scope_banner
from frontend.styles.theme import PALETTE
from services.calculation_service import CalculationService


def render_page(settings: Settings, db: DatabaseManager, repo: EcoTraceRepository) -> None:
    render_page_header(
        "ESG Emissions Calculation Centre",
        "Deterministic Python Decimal emissions engine with transparent unit conversion, sourced factors, and reproducibility checks.",
        tag="DETERMINISTIC DECIMAL ENGINE",
    )

    calc_svc = CalculationService(db, repo)
    active_company, active_period = get_active_workspace()
    render_workspace_scope_banner("Calculations shown and created here attach cleanly to the active entity.")
    factors = calc_svc.list_factors()
    calcs = calc_svc.list_calculations(company=active_company)

    scope_totals = {"Scope 1": Decimal("0"), "Scope 2": Decimal("0"), "Scope 3": Decimal("0")}
    for c in calcs:
        if c["status"] == "CALCULATED" and c.get("output_tco2e") is not None and c["scope"] in scope_totals:
            scope_totals[c["scope"]] += Decimal(str(c["output_tco2e"]))

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_card("Scope 1 Emissions", f"{scope_totals['Scope 1']:,.4f} tCO2e", "Direct combustion & fleet", PALETTE["navy"])
    with k2:
        render_kpi_card("Scope 2 Emissions", f"{scope_totals['Scope 2']:,.4f} tCO2e", "Purchased electricity", PALETTE["forest"])
    with k3:
        render_kpi_card("Scope 3 Emissions", f"{scope_totals['Scope 3']:,.4f} tCO2e", "Value chain & travel", "#3B82F6")
    with k4:
        render_kpi_card("Calculation Records", len(calcs), f"{sum(1 for c in calcs if c['status']=='CALCULATED')} verified")

    col_form, col_chart = st.columns([1.25, 1])
    with col_form:
        with st.container(border=True):
            st.subheader("Run New Emissions Calculation")
            factor_options = {
                f"{f['factor_code']} — {f['scope']} | {f['activity_name']} ({f['factor_value']} {f['factor_unit']})": f
                for f in factors
            }
            factor_options["Missing Factor Simulation (INSUFFICIENT_FACTOR_DATA)"] = None

            with st.form("calc_form"):
                chosen_label = st.selectbox("Reference Emission Factor", list(factor_options.keys()))
                c1, c2, c3 = st.columns(3)
                act_value = c1.text_input("Activity Value", value="12000")
                act_unit = c2.text_input("Activity Unit", value="MWh", help="MWh, kWh, GJ, litres, KL, passenger-km, kg, tonnes")
                methodology = c3.selectbox("Methodology", ["location-based", "market-based", "activity-based"])

                c4, c5, c6 = st.columns(3)
                boundary = c4.text_input("Organisational Boundary", value="Operational Control")
                rep_year = c5.text_input("Reporting Year", value=active_period or "2024")
                contractual = c6.text_input("Contractual Instrument (Scope 2 Mkt)", value="")
                run_btn = st.form_submit_button("Calculate Emissions (Decimal)", type="primary")

            if run_btn:
                chosen_f = factor_options[chosen_label]
                try:
                    rec = calc_svc.run_calculation(
                        scope=chosen_f["scope"] if chosen_f else "Scope 1",
                        activity_name=chosen_f["activity_name"] if chosen_f else "Unlisted Fuel Source",
                        activity_value=act_value,
                        activity_unit=act_unit,
                        factor_code=chosen_f["factor_code"] if chosen_f else None,
                        methodology=methodology,
                        company=active_company,
                        organisational_boundary=boundary.strip() or None,
                        reporting_year=rep_year.strip() or None,
                        contractual_instrument=contractual.strip() or None,
                    )
                    if rec.status == "CALCULATED":
                        st.success(f"Calculated: **{rec.output_tco2e} tCO2e** (`{rec.formula}`)")
                    else:
                        st.warning(f"Status `{rec.status}`: {rec.formula}")
                    st.rerun()
                except EcoTraceError as exc:
                    st.error(str(exc))

    with col_chart:
        with st.container(border=True):
            st.subheader("Scope-Wise Emissions Chart")
            if any(v > 0 for v in scope_totals.values()):
                df_chart = pd.DataFrame([{"Scope": k, "tCO2e": float(v)} for k, v in scope_totals.items()])
                chart = (
                    alt.Chart(df_chart)
                    .mark_bar(cornerRadiusTopLeft=6, cornerRadiusTopRight=6)
                    .encode(
                        x=alt.X("Scope:N", title=None),
                        y=alt.Y("tCO2e:Q", title="Emissions (tCO2e)"),
                        color=alt.Color(
                            "Scope:N",
                            scale=alt.Scale(
                                domain=["Scope 1", "Scope 2", "Scope 3"],
                                range=[PALETTE["navy"], PALETTE["forest"], "#3B82F6"],
                            ),
                            legend=None,
                        ),
                        tooltip=["Scope", alt.Tooltip("tCO2e:Q", format=",.4f")],
                    )
                    .properties(height=275)
                )
                st.altair_chart(chart, use_container_width=True)
            else:
                st.info("Run a calculation on the left to visualize Scope 1 / 2 / 3 emissions.")

    if calcs:
        st.divider()
        st.subheader("Calculation History & Reproducibility Verification")
        paged_calcs, _, _ = paginate_items(calcs, 15, "calc_hist")
        st.dataframe(
            [
                {
                    "ID": c["calculation_id"],
                    "Scope": c["scope"],
                    "Methodology": c["methodology"],
                    "Input": f"{c['activity_value']} {c['original_unit']}",
                    "Converted": f"{c['converted_value']} {c['converted_unit']}",
                    "Factor": c.get("emission_factor_value") or "N/A",
                    "Output (tCO2e)": c.get("output_tco2e") or "N/A",
                    "Status": c["status"],
                    "Boundary": c.get("organisational_boundary") or "-",
                    "Timestamp": c["created_at"],
                }
                for c in paged_calcs
            ],
            use_container_width=True,
            hide_index=True,
        )

        selected_cid = st.selectbox(
            "Inspect Calculation Lineage & Verify Reproducibility",
            [c["calculation_id"] for c in calcs],
            format_func=lambda cid: next(
                (f"{c['calculation_id']} — {c['scope']} {c['activity_name']} ({c.get('output_tco2e') or 'N/A'} tCO2e)" for c in calcs if c["calculation_id"] == cid),
                cid,
            ),
        )
        sel_c = next(c for c in calcs if c["calculation_id"] == selected_cid)
        with st.container(border=True):
            st.markdown(
                f"**Formula Breakdown:** `{sel_c['formula']}`  \n"
                f"**Unit Conversion:** `{sel_c['activity_value']} {sel_c['original_unit']}` → `{sel_c['converted_value']} {sel_c['converted_unit']}`  \n"
                f"**Factor Source & Version:** {sel_c.get('factor_source') or 'N/A'} | Version `{sel_c.get('factor_version') or 'N/A'}`"
            )
            if st.button("Re-Run & Verify Reproducibility"):
                factor_row = None
                if sel_c.get("factor_id"):
                    factor_row = next((f for f in factors if f["factor_id"] == sel_c["factor_id"]), None)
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
                if recheck.output_tco2e == sel_c.get("output_tco2e"):
                    st.success(f"Reproducibility verified: exact Decimal match (`{recheck.output_tco2e} tCO2e`).")
                else:
                    st.error(f"Mismatch detected: original={sel_c.get('output_tco2e')}, recomputed={recheck.output_tco2e}")

    with st.expander("Documented Reference Emission Factors Registry"):
        st.dataframe(
            [
                {
                    "Code": f["factor_code"],
                    "Scope": f["scope"],
                    "Activity": f["activity_name"],
                    "Factor": f"{f['factor_value']} {f['factor_unit']}",
                    "Region": f["region"],
                    "Valid Year": f.get("valid_year") or "-",
                    "Version": f["version"],
                    "Source": f["source_name"],
                    "Reference URL": f["source_url"],
                }
                for f in factors
            ],
            use_container_width=True,
            hide_index=True,
        )

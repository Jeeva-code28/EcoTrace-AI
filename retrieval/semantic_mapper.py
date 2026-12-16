"""Explainable 100-metric ESG question mapper combining terminology, unit guardrails, and embeddings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from retrieval.embeddings import EmbeddingService


@dataclass(frozen=True)
class CanonicalESGMetric:
    name: str
    category: str
    framework_indicator: str
    synonyms: tuple[str, ...]
    compatible_units: tuple[str, ...]
    incompatible_units: tuple[str, ...] = ()
    exclusion_terms: tuple[str, ...] = ()


def _m(
    name: str,
    category: str,
    indicator: str,
    synonyms: tuple[str, ...],
    compatible_units: tuple[str, ...] = (),
    incompatible_units: tuple[str, ...] = (),
    exclusion_terms: tuple[str, ...] = (),
) -> CanonicalESGMetric:
    return CanonicalESGMetric(
        name=name,
        category=category,
        framework_indicator=indicator,
        synonyms=synonyms,
        compatible_units=compatible_units,
        incompatible_units=incompatible_units,
        exclusion_terms=exclusion_terms,
    )


# Full 100-metric Canonical ESG Taxonomy across Environmental (40), Social (30), and Governance (30)
CANONICAL_METRICS: tuple[CanonicalESGMetric, ...] = (
    # --- ENVIRONMENTAL (40) ---
    _m("Scope 1 GHG emissions", "Environmental", "BRSR P6-E7 / GRI 305-1",
       ("scope 1", "scope 1 greenhouse gas", "direct greenhouse gas", "direct ghg", "stationary combustion", "mobile combustion"),
       ("tco2e", "mtco2e", "kgco2e", "tonnes"), ("kl", "m3", "mwh", "kwh", "hours", "%"), ("scope 2", "scope 3", "vehicle", "refrigerant")),
    _m("Scope 2 GHG emissions", "Environmental", "BRSR P6-E7 / GRI 305-2",
       ("scope 2", "indirect greenhouse gas", "indirect ghg", "purchased electricity emissions"),
       ("tco2e", "mtco2e", "kgco2e", "tonnes"), ("kl", "m3", "hours"), ("scope 1", "scope 3", "location-based", "market-based")),
    _m("Scope 2 location-based greenhouse gas emissions", "Environmental", "BRSR P6-E7 / GRI 305-2",
       ("scope 2 location-based", "location-based greenhouse gas", "location-based emissions", "grid-average scope 2"),
       ("tco2e", "mtco2e", "kgco2e"), ("kl", "m3", "hours"), ("market-based", "scope 1", "scope 3")),
    _m("Scope 2 market-based greenhouse gas emissions", "Environmental", "BRSR P6-E7 / GRI 305-2",
       ("scope 2 market-based", "market-based greenhouse gas", "market-based emissions", "contractual instruments scope 2"),
       ("tco2e", "mtco2e", "kgco2e"), ("kl", "m3", "hours"), ("location-based", "scope 1", "scope 3")),
    _m("Scope 3 GHG emissions", "Environmental", "BRSR P6-L2 / GRI 305-3",
       ("scope 3", "scope 3 greenhouse gas", "value chain emissions", "upstream emissions", "downstream emissions", "business travel emissions"),
       ("tco2e", "mtco2e", "kgco2e"), ("kl", "m3", "hours"), ("scope 1", "scope 2")),
    _m("Total gross greenhouse gas emissions", "Environmental", "BRSR P6-E7 / GRI 305",
       ("total gross greenhouse gas", "gross ghg emissions", "combined scope 1 2 3", "total ghg emissions"),
       ("tco2e", "mtco2e"), ("kl", "m3"), ("intensity", "biogenic", "removals")),
    _m("Greenhouse gas emissions intensity", "Environmental", "BRSR P6-E7 / GRI 305-4",
       ("greenhouse gas emissions intensity", "ghg emissions intensity", "carbon intensity", "tco2e per"),
       ("tco2e", "denominator"), ("kl", "m3"), ("energy consumption intensity", "water withdrawal intensity")),
    _m("Biogenic carbon dioxide emissions", "Environmental", "GRI 305-1 / GHG Protocol",
       ("biogenic carbon dioxide", "biogenic co2", "biogenic emissions", "biomass co2"),
       ("tco2e", "tonnes"), ("kl", "m3")),
    _m("Emissions from company-owned vehicles", "Environmental", "BRSR P6-E7 / GRI 305-1",
       ("company-owned vehicles", "fleet emissions", "owned vehicles emissions", "company fleet ghg"),
       ("tco2e", "kgco2e"), ("kl", "m3")),
    _m("Emissions from refrigerant leakage", "Environmental", "GRI 305-1 / GHG Protocol",
       ("refrigerant leakage", "fugitive refrigerant", "hfc emissions", "cooling refrigerant"),
       ("kg", "tco2e"), ("mwh", "kwh")),
    _m("GHG removals and carbon sequestration", "Environmental", "GHG Protocol / IFRS S2",
       ("ghg removals", "carbon sequestration", "carbon removals", "biological carbon sink"),
       ("tco2e", "tonnes"), ("mwh", "kl")),
    _m("Electricity consumption", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("electricity consumption", "purchased electricity", "purchased electrical energy", "electrical energy", "electricity usage", "grid electricity", "power consumed"),
       ("mwh", "kwh", "gwh", "gj", "tj", "mj"), ("kl", "m3", "tco2e", "hours"), ("renewable electricity",)),
    _m("Renewable energy", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("renewable energy", "clean energy", "solar power", "wind energy"),
       ("mwh", "kwh", "gj", "%"), ("kl", "m3")),
    _m("Renewable electricity consumption", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("renewable electricity consumption", "renewable power purchased", "green electricity consumed"),
       ("mwh", "kwh", "gj"), ("kl", "m3", "tco2e"), ("on-site renewable", "share")),
    _m("On-site renewable energy generated", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("on-site renewable energy", "onsite solar", "captive solar", "self-generated renewable"),
       ("mwh", "kwh", "gj"), ("kl", "m3")),
    _m("Renewable energy share of total energy consumption", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("renewable energy share", "percentage of renewable energy", "share of renewable"),
       ("%",), ("kl", "m3", "tco2e")),
    _m("Total energy consumption", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("total energy consumption", "total energy", "overall energy consumption", "organisation energy consumption"),
       ("gj", "tj", "mj", "mwh", "kwh"), ("kl", "m3", "tco2e"), ("intensity", "savings", "renewable energy share", "electrical")),
    _m("Energy consumption intensity", "Environmental", "BRSR P6-E1 / GRI 302-3",
       ("energy consumption intensity", "energy intensity", "mwh per"),
       ("mwh", "gj", "denominator"), ("kl", "tco2e")),
    _m("Energy savings achieved through efficiency projects", "Environmental", "GRI 302-4",
       ("energy savings", "efficiency projects", "energy reduction initiatives", "energy conserved"),
       ("mwh", "gj", "kwh"), ("kl", "tco2e")),
    _m("Diesel consumption", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("diesel consumption", "diesel fuel", "diesel used", "litres of diesel"),
       ("litres", "liters", "kl", "gj"), ("mwh", "tco2e")),
    _m("Petrol consumption", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("petrol consumption", "gasoline consumption", "petrol fuel", "motor spirit"),
       ("litres", "liters", "kl", "gj"), ("mwh", "tco2e")),
    _m("Natural gas consumption", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("natural gas consumption", "natural gas", "png", "cng consumption"),
       ("m3", "gj", "kwh", "mwh"), ("tco2e", "tonnes")),
    _m("Fuel consumption by fuel type", "Environmental", "BRSR P6-E1 / GRI 302-1",
       ("fuel consumption by fuel type", "fuel consumption breakdown", "fuels consumed by type"),
       ("litres", "kg", "m3", "gj"), ("tco2e",)),
    _m("Purchased steam, heating and cooling consumption", "Environmental", "GRI 302-1",
       ("purchased steam", "heating and cooling", "district heating", "district cooling", "chilled water energy"),
       ("mwh", "gj"), ("kl", "tco2e")),
    _m("Water withdrawal", "Environmental", "BRSR P6-E3 / GRI 303-3",
       ("water withdrawal", "total water withdrawal", "water withdrawn", "freshwater withdrawal", "municipal water"),
       ("kl", "m3", "ml", "litres", "liters"), ("mwh", "kwh", "tco2e"), ("water consumption", "water discharge", "groundwater", "surface water", "seawater", "third-party", "intensity")),
    _m("Groundwater withdrawal", "Environmental", "BRSR P6-E3 / GRI 303-3",
       ("groundwater withdrawal", "groundwater extracted", "borewell water"),
       ("kl", "m3", "ml"), ("mwh", "kwh", "tco2e")),
    _m("Surface water withdrawal", "Environmental", "BRSR P6-E3 / GRI 303-3",
       ("surface water withdrawal", "river water", "lake water", "surface water"),
       ("kl", "m3", "ml"), ("mwh", "kwh", "tco2e")),
    _m("Seawater withdrawal", "Environmental", "BRSR P6-E3 / GRI 303-3",
       ("seawater withdrawal", "marine water", "saline water withdrawal"),
       ("kl", "m3", "ml"), ("mwh", "kwh", "tco2e")),
    _m("Third-party water withdrawal", "Environmental", "BRSR P6-E3 / GRI 303-3",
       ("third-party water", "third party water withdrawal", "municipal utility water", "tanker water"),
       ("kl", "m3", "ml"), ("mwh", "kwh", "tco2e")),
    _m("Water consumption", "Environmental", "BRSR P6-E3 / GRI 303-5",
       ("water consumption", "total water consumption", "total water consumed", "net water consumption"),
       ("kl", "m3", "ml", "litres", "liters"), ("mwh", "kwh", "tco2e"), ("water withdrawal", "water discharge", "wastewater")),
    _m("Water discharge", "Environmental", "BRSR P6-E4 / GRI 303-4",
       ("water discharge", "total water discharge", "water discharged", "effluent discharge", "wastewater discharged"),
       ("kl", "m3", "ml", "litres", "liters"), ("mwh", "kwh", "tco2e"), ("water withdrawal", "water consumption", "treated before discharge")),
    _m("Wastewater recycled", "Environmental", "BRSR P6-E4 / GRI 303-3",
       ("wastewater recycled", "water recycled or reused", "water recycled", "water reused", "zero liquid discharge", "zld"),
       ("kl", "m3", "%", "litres"), ("mwh", "kwh", "tco2e")),
    _m("Wastewater treated before discharge", "Environmental", "BRSR P6-E4 / GRI 303-4",
       ("wastewater treated before discharge", "effluent treated", "sewage treatment", "stp treated"),
       ("kl", "m3", "%"), ("mwh", "kwh", "tco2e")),
    _m("Water withdrawal intensity", "Environmental", "BRSR P6-E3 / GRI 303",
       ("water withdrawal intensity", "water intensity", "m3 per"),
       ("m3", "kl", "denominator"), ("mwh", "tco2e")),
    _m("Operations located in water-stressed areas", "Environmental", "BRSR P6-E3 / GRI 303-3",
       ("water-stressed areas", "water stressed", "baseline water stress", "sites in water-stressed"),
       ("sites", "%"), ("mwh", "tco2e")),
    _m("Waste generated", "Environmental", "BRSR P6-E9 / GRI 306-3",
       ("total waste generated", "waste generated", "overall waste"),
       ("mt", "tonnes", "kg"), ("mwh", "kwh", "kl"), ("hazardous waste", "non-hazardous waste", "waste recycled", "waste reused", "incineration", "landfill")),
    _m("Hazardous waste generated", "Environmental", "BRSR P6-E9 / GRI 306-3",
       ("hazardous waste generated", "hazardous waste", "e-waste", "bio-medical waste", "battery waste"),
       ("mt", "tonnes", "kg"), ("mwh", "kwh", "kl"), ("non-hazardous",)),
    _m("Non-hazardous waste generated", "Environmental", "BRSR P6-E9 / GRI 306-3",
       ("non-hazardous waste generated", "non-hazardous waste", "municipal solid waste", "paper and food waste"),
       ("mt", "tonnes", "kg"), ("mwh", "kwh", "kl")),
    _m("Waste recycled", "Environmental", "BRSR P6-E9 / GRI 306-4",
       ("waste recycled", "waste diverted for recycling", "recycled waste"),
       ("mt", "tonnes", "kg", "%"), ("mwh", "kwh", "kl")),
    _m("Waste reused", "Environmental", "BRSR P6-E9 / GRI 306-4",
       ("waste reused", "waste prepared for reuse", "reused materials"),
       ("mt", "tonnes", "kg", "%"), ("mwh", "kwh", "kl")),
    _m("Waste sent for incineration", "Environmental", "BRSR P6-E9 / GRI 306-5",
       ("waste sent for incineration", "incineration", "waste-to-energy incineration"),
       ("mt", "tonnes", "kg"), ("mwh", "kwh", "kl")),
    _m("Waste sent to landfill", "Environmental", "BRSR P6-E9 / GRI 306-5",
       ("waste sent to landfill", "landfill", "waste disposed in landfill"),
       ("mt", "tonnes", "kg"), ("mwh", "kwh", "kl")),

    # --- SOCIAL (30) ---
    _m("Total number of employees", "Social", "BRSR P3-E1 / GRI 2-7",
       ("total number of employees", "total employees", "total workforce headcount", "headcount"),
       ("employees", "count", "fte"), ("tco2e", "mwh", "kl"), ("contract workers", "permanent employees", "temporary")),
    _m("Permanent employees", "Social", "BRSR P3-E1 / GRI 2-7",
       ("permanent employees", "full-time permanent", "permanent workforce"),
       ("employees", "count"), ("tco2e", "mwh", "kl")),
    _m("Temporary and fixed-term employees", "Social", "BRSR P3-E1 / GRI 2-7",
       ("temporary and fixed-term", "fixed-term employees", "temporary employees", "non-permanent employees"),
       ("employees", "count"), ("tco2e", "mwh", "kl")),
    _m("Contract workers", "Social", "BRSR P3-E1 / GRI 2-8",
       ("contract workers", "workers who are not employees", "contractual workforce", "third-party workers"),
       ("workers", "count"), ("tco2e", "mwh", "kl")),
    _m("Employees by gender", "Social", "BRSR P3-E1 / GRI 405-1",
       ("employees by gender", "gender breakdown", "male and female employees", "gender composition"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Employees by age group", "Social", "BRSR P3-E1 / GRI 405-1",
       ("employees by age group", "age group breakdown", "under 30", "30-50", "over 50"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Employees in managerial positions by gender", "Social", "GRI 405-1",
       ("managerial positions by gender", "women in management", "female managers", "leadership diversity"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Employees with disabilities", "Social", "BRSR P3-E1 / GRI 405-1",
       ("employees with disabilities", "differently abled", "persons with disabilities", "pwd employees"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("New employee hires", "Social", "GRI 401-1",
       ("new employee hires", "new hires", "newly hired employees", "recruitment"),
       ("hires", "employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Employee turnover rate", "Social", "BRSR P3-E1 / GRI 401-1",
       ("employee turnover rate", "attrition rate", "voluntary turnover", "staff attrition"),
       ("%",), ("tco2e", "mwh", "kl")),
    _m("Workforce diversity", "Social", "BRSR P3-E1 / GRI 405-1",
       ("workforce diversity", "gender diversity", "diverse workforce", "inclusion metrics"),
       ("%", "employees", "fte"), ("tco2e", "mwh", "kl"), ("board", "training")),
    _m("Diversity and inclusion training participation", "Social", "GRI 404 / DEI",
       ("diversity and inclusion training", "dei training", "inclusion training participation"),
       ("participants", "%"), ("tco2e", "mwh", "kl")),
    _m("Gender pay gap", "Social", "BRSR P5-E3 / GRI 405-2",
       ("gender pay gap", "pay gap between men and women", "median gender pay"),
       ("%", "currency"), ("tco2e", "mwh", "kl")),
    _m("Equal remuneration review results", "Social", "BRSR P5-E3 / GRI 405-2",
       ("equal remuneration", "pay equity review", "remuneration ratio"),
       ("findings", "ratio"), ("tco2e", "mwh", "kl")),
    _m("Reported discrimination incidents", "Social", "BRSR P5-E6 / GRI 406-1",
       ("reported discrimination incidents", "discrimination complaints", "harassment reports"),
       ("incidents", "count"), ("tco2e", "mwh", "kl"), ("substantiated",)),
    _m("Substantiated discrimination incidents", "Social", "GRI 406-1",
       ("substantiated discrimination incidents", "confirmed discrimination", "upheld discrimination"),
       ("incidents", "count"), ("tco2e", "mwh", "kl")),
    _m("Employees covered by health and wellbeing benefits", "Social", "BRSR P3-E2 / GRI 401-2",
       ("health and wellbeing benefits", "medical insurance", "wellbeing coverage", "health benefits"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Parental leave utilisation", "Social", "BRSR P3-E5 / GRI 401-3",
       ("parental leave utilisation", "maternity leave", "paternity leave", "employees taking parental leave"),
       ("employees", "count"), ("tco2e", "mwh", "kl"), ("return-to-work",)),
    _m("Return-to-work rate after parental leave", "Social", "BRSR P3-E5 / GRI 401-3",
       ("return-to-work rate", "return to work after parental leave", "retention after parental leave"),
       ("%",), ("tco2e", "mwh", "kl")),
    _m("Occupational health & safety", "Social", "BRSR P3-E11 / GRI 403",
       ("occupational health and safety", "workplace safety", "ohs performance"),
       ("rate", "count", "%"), ("tco2e", "mwh", "kl")),
    _m("Health and safety management system coverage", "Social", "BRSR P3-E10 / GRI 403-1",
       ("health and safety management system", "iso 45001", "ohs management system coverage"),
       ("%", "sites"), ("tco2e", "mwh", "kl")),
    _m("Employees receiving occupational health and safety training", "Social", "BRSR P3-E8 / GRI 403-5",
       ("health and safety training", "ohs training", "safety training participation"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Lost-time injury frequency rate", "Social", "BRSR P3-E11 / GRI 403-9",
       ("lost-time injury frequency rate", "ltifr", "lost time injury rate"),
       ("rate", "multiplier"), ("tco2e", "mwh", "kl")),
    _m("Recordable work-related injuries", "Social", "BRSR P3-E11 / GRI 403-9",
       ("recordable work-related injuries", "recordable injuries", "workplace injuries"),
       ("injuries", "count"), ("tco2e", "mwh", "kl"), ("contractor", "fatalities")),
    _m("Contractor work-related injuries", "Social", "BRSR P3-E11 / GRI 403-9",
       ("contractor work-related injuries", "contractor injuries", "contract worker injuries"),
       ("injuries", "count"), ("tco2e", "mwh", "kl")),
    _m("Near-miss incidents reported", "Social", "GRI 403-9",
       ("near-miss incidents", "near miss", "safety near-misses"),
       ("incidents", "count"), ("tco2e", "mwh", "kl")),
    _m("Work-related fatalities", "Social", "BRSR P3-E11 / GRI 403-9",
       ("work-related fatalities", "fatalities", "workplace deaths"),
       ("fatalities", "count"), ("tco2e", "mwh", "kl")),
    _m("Training & development", "Social", "BRSR P3-E8 / GRI 404",
       ("training and development", "skill upgradation", "employee upskilling"),
       ("hours", "%"), ("tco2e", "kl")),
    _m("Total employee training hours", "Social", "BRSR P3-E8 / GRI 404-1",
       ("total employee training hours", "total training hours", "aggregate learning hours"),
       ("hours",), ("tco2e", "kl"), ("average",)),
    _m("Average employee training hours", "Social", "GRI 404-1",
       ("average employee training hours", "average training hours per employee", "mean training hours"),
       ("hours",), ("tco2e", "kl"), ("by employee category",)),
    _m("Average learning hours by employee category", "Social", "GRI 404-1",
       ("average learning hours by employee category", "training hours by category", "learning hours per category"),
       ("hours",), ("tco2e", "kl")),
    _m("Employee training expenditure", "Social", "GRI 404",
       ("employee training expenditure", "training spend", "learning and development budget"),
       ("currency", "inr", "usd"), ("tco2e", "kl")),
    _m("Employees receiving performance and career development reviews", "Social", "BRSR P3-E9 / GRI 404-3",
       ("performance and career development reviews", "performance appraisal", "career development reviews"),
       ("employees", "%"), ("tco2e", "kl")),

    # --- GOVERNANCE (30) ---
    _m("Board governance & oversight", "Governance", "BRSR Section A / GRI 2-9",
       ("board governance", "governance structure", "corporate governance"),
       ("%", "count", "description"), ("tco2e", "mwh", "kl")),
    _m("Board oversight of sustainability matters", "Governance", "BRSR Section A / GRI 2-12",
       ("board oversight of sustainability", "sustainability committee", "esg committee", "board oversight of esg", "climate oversight"),
       ("description",), ("tco2e", "mwh", "kl")),
    _m("Management accountability for ESG performance", "Governance", "GRI 2-13 / IFRS S1",
       ("management accountability for esg", "executive accountability", "delegation of esg responsibility"),
       ("roles", "description"), ("tco2e", "mwh", "kl")),
    _m("Total number of board members", "Governance", "BRSR Section A / GRI 2-9",
       ("total number of board members", "board size", "directors on the board total"),
       ("members", "count"), ("tco2e", "mwh", "kl"), ("women", "independent")),
    _m("Independent directors on the board", "Governance", "SEBI LODR / GRI 2-9",
       ("independent directors on the board", "independent directors", "non-executive independent"),
       ("directors", "%"), ("tco2e", "mwh", "kl")),
    _m("Women on the board", "Governance", "BRSR Section A / GRI 405-1",
       ("women on the board", "female directors", "women directors", "board gender diversity"),
       ("directors", "%"), ("tco2e", "mwh", "kl")),
    _m("Board committee composition", "Governance", "GRI 2-9 / SEBI LODR",
       ("board committee composition", "audit committee", "nomination and remuneration committee", "committee members"),
       ("members", "committee"), ("tco2e", "mwh", "kl")),
    _m("Board meeting frequency", "Governance", "SEBI LODR / GRI 2-9",
       ("board meeting frequency", "number of board meetings", "meetings held by the board"),
       ("meetings", "count"), ("tco2e", "mwh", "kl")),
    _m("Board meeting attendance", "Governance", "SEBI LODR / GRI 2-9",
       ("board meeting attendance", "director attendance", "attendance rate at board meetings"),
       ("%", "count"), ("tco2e", "mwh", "kl")),
    _m("Executive remuneration linked to ESG performance", "Governance", "GRI 2-19 / BRSR",
       ("executive remuneration linked to esg", "esg-linked compensation", "sustainability bonus", "executive pay esg"),
       ("%", "description"), ("tco2e", "mwh", "kl")),
    _m("Employees completing business ethics training", "Governance", "BRSR P1-E1 / GRI 205-2",
       ("business ethics training", "code of conduct training", "ethics training"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Employees completing anti-bribery and anti-corruption training", "Governance", "BRSR P1-E1 / GRI 205-2",
       ("anti-bribery and anti-corruption training", "abac training", "anti-corruption training"),
       ("employees", "%"), ("tco2e", "mwh", "kl")),
    _m("Confirmed corruption incidents", "Governance", "BRSR P1-E5 / GRI 205-3",
       ("confirmed corruption incidents", "corruption incidents", "bribery cases confirmed"),
       ("incidents", "count"), ("tco2e", "mwh", "kl")),
    _m("Legal actions related to corruption or bribery", "Governance", "BRSR P1-E5 / GRI 205-3",
       ("legal actions related to corruption", "corruption lawsuits", "bribery legal proceedings"),
       ("cases", "description"), ("tco2e", "mwh", "kl")),
    _m("Conflict-of-interest declarations submitted", "Governance", "BRSR P1-E6 / GRI 2-15",
       ("conflict-of-interest declarations", "conflict of interest", "coi disclosures"),
       ("declarations", "%"), ("tco2e", "mwh", "kl")),
    _m("Whistleblower reports received", "Governance", "BRSR P1 / GRI 2-26",
       ("whistleblower reports received", "whistleblower complaints", "ethics helpline reports", "vigil mechanism"),
       ("reports", "count"), ("tco2e", "mwh", "kl"), ("resolved",)),
    _m("Whistleblower reports resolved", "Governance", "BRSR P1 / GRI 2-26",
       ("whistleblower reports resolved", "whistleblower cases closed", "resolved ethics complaints"),
       ("reports", "%"), ("tco2e", "mwh", "kl")),
    _m("Enterprise risk assessments conducted", "Governance", "BRSR Section A / COSO",
       ("enterprise risk assessments", "erm assessments", "risk management reviews"),
       ("assessments", "count"), ("tco2e", "mwh", "kl")),
    _m("Material ESG risks identified", "Governance", "BRSR Section A / GRI 3-2",
       ("material esg risks", "materiality assessment risks", "principal sustainability risks"),
       ("risks", "description"), ("tco2e", "mwh", "kl")),
    _m("Climate-related risks identified", "Governance", "IFRS S2 / TCFD",
       ("climate-related risks", "physical and transition risks", "tcfd risks", "climate risk"),
       ("risks", "description"), ("tco2e", "mwh", "kl")),
    _m("Cybersecurity incidents", "Governance", "BRSR P9 / NIST",
       ("cybersecurity incidents", "cyber attacks", "security breaches", "information security incidents"),
       ("incidents", "count"), ("tco2e", "mwh", "kl")),
    _m("Personal data breaches", "Governance", "BRSR P9-E7 / GRI 418-1",
       ("personal data breaches", "data privacy breaches", "customer privacy complaints", "gdpr breaches"),
       ("breaches", "count"), ("tco2e", "mwh", "kl")),
    _m("ESG data controls and verification procedures", "Governance", "BRSR Core / ISAE 3000",
       ("esg data controls", "verification procedures", "external assurance", "reasonable assurance"),
       ("description",), ("tco2e", "mwh", "kl")),
    _m("Internal audit findings related to ESG controls", "Governance", "IIA / BRSR Core",
       ("internal audit findings related to esg", "esg control audit findings", "sustainability internal audit"),
       ("findings", "count"), ("tco2e", "mwh", "kl")),
    _m("Open internal audit findings", "Governance", "IIA / Internal Audit",
       ("open internal audit findings", "unresolved audit findings", "pending internal audit"),
       ("findings", "count"), ("tco2e", "mwh", "kl")),
    _m("Supplier code of conduct coverage", "Governance", "BRSR P8 / GRI 414",
       ("supplier code of conduct", "vendor code of conduct", "suppliers covered by code"),
       ("%", "suppliers"), ("tco2e", "mwh", "kl")),
    _m("Suppliers assessed for ESG risks", "Governance", "BRSR P8 / GRI 308-1 / 414-1",
       ("suppliers assessed for esg", "supplier esg assessment", "vendor sustainability audit"),
       ("suppliers", "%"), ("tco2e", "mwh", "kl")),
    _m("Supplier corrective action plans closed", "Governance", "BRSR P8 / GRI 414-2",
       ("supplier corrective action plans", "vendor corrective action", "capa closed"),
       ("plans", "%"), ("tco2e", "mwh", "kl")),
    _m("Political contributions made by the organisation", "Governance", "GRI 415-1 / BRSR P7",
       ("political contributions", "lobbying contributions", "political donations"),
       ("currency", "recipients"), ("tco2e", "mwh", "kl")),
    _m("Regulatory fines and penalties", "Governance", "BRSR P1-E4 / GRI 2-27",
       ("regulatory fines and penalties", "monetary penalties", "non-compliance fines", "statutory penalties"),
       ("currency", "cases"), ("tco2e", "mwh", "kl")),
    _m("Tax transparency and tax governance disclosures", "Governance", "GRI 207-1 / 207-4",
       ("tax transparency", "tax governance", "country-by-country tax", "effective tax rate"),
       ("description", "currency"), ("tco2e", "mwh", "kl")),
)


@dataclass
class SemanticMappingResult:
    mapped_metric: str | None
    mapped_category: str | None
    framework_indicator: str | None
    confidence: float
    method: str
    ambiguous: bool = False
    explanation: str = ""
    top_candidates: list[str] = field(default_factory=list)


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _unit_tokens(unit_text: str | None) -> set[str]:
    if not unit_text:
        return set()
    return {t for t in re.findall(r"[a-z0-9%]+", unit_text.lower()) if t not in {"or", "and", "per", "of", "the"}}


class SemanticQuestionMapper:
    """Maps diverse ESG question phrasings to 100 canonical ESG metrics with explainability & guardrails."""

    def __init__(self, embeddings: EmbeddingService | None = None) -> None:
        self.embeddings = embeddings
        self._metric_vecs: np.ndarray | None = None

    def _ensure_metric_vectors(self) -> np.ndarray | None:
        if self._metric_vecs is not None:
            return self._metric_vecs
        if not self.embeddings or not self.embeddings.is_available:
            return None
        descriptions = [
            f"{m.name} ({m.category}): {', '.join(m.synonyms)}" for m in CANONICAL_METRICS
        ]
        vecs = self.embeddings.embed_texts(descriptions)
        self._metric_vecs = vecs
        return vecs

    def map_question(
        self,
        question_text: str,
        *,
        hint_metric_name: str | None = None,
        expected_unit: str | None = None,
        use_embeddings: bool = True,
    ) -> SemanticMappingResult:
        combined = f"{hint_metric_name or ''} {question_text}".strip()
        if not combined:
            return SemanticMappingResult(
                None, None, None, 0.0, "empty_question", ambiguous=False, explanation="Question text is empty."
            )

        q_lower = combined.lower()
        q_tokens = _tokenize(combined)
        hint_lower = (hint_metric_name or "").strip().lower()
        u_tokens = _unit_tokens(expected_unit)

        sem_sims: np.ndarray | None = None
        if use_embeddings:
            m_vecs = self._ensure_metric_vectors()
            if m_vecs is not None and self.embeddings is not None:
                q_vec = self.embeddings.embed_texts([combined])
                if q_vec is not None and len(q_vec) > 0:
                    sem_sims = (m_vecs @ q_vec[0]).astype(float)

        scored: list[tuple[float, float, int, CanonicalESGMetric, list[str]]] = []
        used_sem = False

        for idx, metric in enumerate(CANONICAL_METRICS):
            if u_tokens and u_tokens.issubset(set(metric.incompatible_units)):
                continue
            if any(ex in q_lower for ex in metric.exclusion_terms) and not any(
                syn in q_lower for syn in metric.synonyms
            ):
                continue

            matched_syns = [syn for syn in metric.synonyms if syn in q_lower]
            exact_name_hit = metric.name.lower() in q_lower or (hint_lower and hint_lower == metric.name.lower())
            syn_tokens = set().union(*(_tokenize(s) for s in metric.synonyms)) | _tokenize(metric.name)
            overlap_cnt = len(q_tokens & syn_tokens)
            overlap = overlap_cnt / max(1, min(len(q_tokens), len(syn_tokens)))
            # Reward longer, more specific phrase matches
            max_phrase_len = max((len(s.split()) for s in matched_syns), default=0)
            phrase_boost = 0.50 if exact_name_hit else min(0.65, 0.35 * len(matched_syns) + 0.06 * max_phrase_len)
            rule_score = min(1.0, phrase_boost + (0.35 * overlap))

            if u_tokens and (u_tokens & set(metric.compatible_units)):
                rule_score = min(1.0, rule_score + 0.10)

            sem_score = 0.0
            if sem_sims is not None:
                sem_score = float(max(0.0, sem_sims[idx]))
                # Do not let generic embedding similarity suppress strong exact rule matches
                score = max(0.75 * rule_score + 0.25 * sem_score, rule_score * 0.92 if exact_name_hit or matched_syns else 0.0)
                if not matched_syns and overlap < 0.20:
                    score = 0.55 * rule_score + 0.45 * sem_score
                used_sem = True
            else:
                score = rule_score

            # Require at least some domain token overlap or phrase hit so non-ESG questions aren't forced
            if not matched_syns and not exact_name_hit and overlap < 0.22:
                continue

            scored.append((score, rule_score, len(matched_syns), metric, matched_syns))

        if not scored:
            return SemanticMappingResult(
                mapped_metric=None,
                mapped_category=None,
                framework_indicator=None,
                confidence=0.0,
                method="unmapped",
                ambiguous=False,
                explanation="No canonical ESG metric matched above domain guardrail; left unmapped.",
            )

        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        best_score, best_rule, _hits, best_metric, best_syns = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        second_name = scored[1][3].name if len(scored) > 1 else None
        top_names = [f"{item[3].name} ({item[0]:.2f})" for item in scored[:3]]

        if best_score < 0.34:
            return SemanticMappingResult(
                mapped_metric=None,
                mapped_category=None,
                framework_indicator=None,
                confidence=round(best_score, 4),
                method="unmapped",
                ambiguous=False,
                explanation=f"Top candidate '{best_metric.name}' scored {best_score:.2f} < 0.34 threshold; left unmapped.",
                top_candidates=top_names,
            )

        exact_winner = best_metric.name.lower() in q_lower or (hint_lower and hint_lower == best_metric.name.lower())
        is_ambiguous = (not exact_winner) and (len(scored) > 1) and ((best_score - second_score) < 0.025)

        why_parts = [f"Matched '{best_metric.name}' [{best_metric.category}]"]
        if best_syns:
            why_parts.append(f"phrases={best_syns[:2]}")
        if u_tokens & set(best_metric.compatible_units):
            why_parts.append(f"unit_ok={sorted(u_tokens & set(best_metric.compatible_units))}")
        if is_ambiguous and second_name:
            why_parts.append(f"close runner-up='{second_name}' ({second_score:.2f})")

        return SemanticMappingResult(
            mapped_metric=best_metric.name,
            mapped_category=best_metric.category,
            framework_indicator=best_metric.framework_indicator,
            confidence=round(min(1.0, best_score), 4),
            method="rules+fastembed" if used_sem else "rules+keyword",
            ambiguous=is_ambiguous,
            explanation="; ".join(why_parts),
            top_candidates=top_names,
        )

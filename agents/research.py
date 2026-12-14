"""Agent 3: Research Agent — identifies ESG metric requirements, gaps, and primary sources."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent

_METRIC_CATALOG: dict[str, tuple[str, str]] = {
    "Scope 1 GHG emissions": ("Environmental", "GHG inventory; diesel/fuel invoices; refrigerant logs"),
    "Scope 2 GHG emissions": ("Environmental", "Utility electricity bills; grid emission factor & PPA/I-REC records"),
    "Electricity consumption": ("Environmental", "Monthly utility invoices; sub-meter energy ledger"),
    "Water withdrawal": ("Environmental", "Municipal/borewell water meter logs; STP intake records"),
    "Waste generated": ("Environmental", "Hazardous & non-hazardous waste manifest; recycler receipts"),
    "Workforce diversity": ("Social", "HR headcount ledger by gender and employee category"),
    "Occupational health & safety": ("Social", "EHS incident register; LTIFR and safety audit logs"),
    "Board governance & oversight": ("Governance", "Board charter; ESG committee minutes; BRSR Section A/B"),
}


class ResearchInput(BaseModel):
    company: str | None = None
    reporting_year: str | None = None
    questionnaire_id: str | None = None
    focus_topics: list[str] = Field(default_factory=list)


class ResearchRequirementItem(BaseModel):
    metric_name: str
    esg_category: str
    available: bool
    recommended_primary_sources: str


class ResearchOutput(BaseModel):
    required_metrics: list[str] = Field(default_factory=list)
    missing_metrics: list[str] = Field(default_factory=list)
    requirements: list[ResearchRequirementItem] = Field(default_factory=list)
    suggested_queries: list[str] = Field(default_factory=list)
    summary: str


class ResearchAgent(BaseAgent):
    agent_id = "research"
    name = "Research Agent"
    description = "Identifies required ESG metrics, categories, primary sources, and evidence gaps."
    dependencies = ("planner",)
    input_schema = ResearchInput
    output_schema = ResearchOutput

    def run(self, payload: ResearchInput, ctx: AgentContext) -> tuple[ResearchOutput, list[str], int | None]:
        required_map: dict[str, tuple[str, str]] = dict(_METRIC_CATALOG)

        if payload.focus_topics:
            filtered: dict[str, tuple[str, str]] = {}
            for topic in payload.focus_topics:
                t_low = topic.lower()
                for m_name, meta in _METRIC_CATALOG.items():
                    if t_low in m_name.lower() or t_low in meta[0].lower() or t_low in meta[1].lower():
                        filtered[m_name] = meta
            if filtered:
                required_map = filtered
        elif payload.questionnaire_id:
            q_rows = ctx.repo.list_questions(payload.questionnaire_id)
            q_map: dict[str, tuple[str, str]] = {}
            for q in q_rows:
                m_name = (q.get("metric_name") or "").strip()
                if m_name and m_name not in q_map:
                    q_map[m_name] = (
                        str(q.get("category") or "General ESG"),
                        str(q.get("suggested_evidence") or "Primary corporate ESG report / operational records"),
                    )
                if len(q_map) >= 25:
                    break
            if q_map:
                required_map = q_map

        ev_rows = ctx.repo.list_evidence(limit=5000)
        if payload.company:
            ev_rows = [
                e for e in ev_rows
                if (e.get("company") or "").strip().lower() == payload.company.strip().lower()
            ]
        if payload.reporting_year:
            yr_target = str(payload.reporting_year).strip().lower()
            ev_rows = [
                e for e in ev_rows
                if yr_target in {
                    str(e.get("reporting_year") or "").strip().lower(),
                    str(e.get("reporting_period") or "").strip().lower(),
                }
            ]

        present_haystack = [
            f"{e.get('metric_name') or ''} {e.get('source_text') or ''}".lower()
            for e in ev_rows
        ]

        requirements: list[ResearchRequirementItem] = []
        missing: list[str] = []
        for m_name, (cat, primary_src) in required_map.items():
            m_low = m_name.lower()
            m_tokens = [w for w in m_low.split() if len(w) >= 4]
            is_present = any(
                m_low in hay or (len(m_tokens) >= 2 and all(tok in hay for tok in m_tokens[:2]))
                for hay in present_haystack
            )
            if not is_present:
                missing.append(m_name)
            requirements.append(
                ResearchRequirementItem(
                    metric_name=m_name,
                    esg_category=cat,
                    available=is_present,
                    recommended_primary_sources=primary_src,
                )
            )

        queries: list[str] = []
        if payload.company and missing:
            yr = f" {payload.reporting_year}" if payload.reporting_year else ""
            queries.append(f"{payload.company} BRSR sustainability report{yr}".strip())
            queries.append(f"{payload.company} ESG GHG emissions energy water report{yr}".strip())

        logs = [
            f"Evaluated {len(required_map)} metrics (company={payload.company or 'Any'}, year={payload.reporting_year or 'Any'}).",
            f"Missing evidence for {len(missing)} metric(s): {missing[:6]}",
        ]
        out = ResearchOutput(
            required_metrics=list(required_map.keys()),
            missing_metrics=missing,
            requirements=requirements,
            suggested_queries=queries,
            summary=f"Identified {len(missing)} missing ESG metric(s) out of {len(required_map)}.",
        )
        ctx.artifacts["research"] = out.model_dump()
        return out, logs, None

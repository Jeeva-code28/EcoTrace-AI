"""Agent 4: Web Search Agent — searches public ESG disclosures via DDGS when enabled."""

from __future__ import annotations

from urllib.parse import urlparse
from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent, utc_now_iso
from core.exceptions import TransientAgentError


class WebSearchInput(BaseModel):
    queries: list[str] = Field(default_factory=list)
    company: str | None = None
    max_results: int = 5
    raise_on_network_error: bool = False


class WebSearchResultItem(BaseModel):
    title: str
    url: str
    snippet: str
    published_date: str | None = None
    retrieved_at: str
    source_tier: str = "secondary"


class WebSearchOutput(BaseModel):
    results: list[WebSearchResultItem] = Field(default_factory=list)
    capability_available: bool = True
    skipped: bool = False
    error_message: str | None = None
    summary: str


def _classify_source_tier(url: str, company: str | None) -> str:
    host = urlparse(url).netloc.lower()
    official_domains = (".gov", ".gov.in", ".nic.in", "sebi.gov.in", "sec.gov", "globalreporting.org", "ifrs.org", "efrag.org", "ghgprotocol.org")
    if any(host.endswith(d) or f".{d}" in host or host == d for d in official_domains):
        return "official"
    if company:
        comp_slug = "".join(ch for ch in company.lower() if ch.isalnum())
        if comp_slug and comp_slug in host.replace("-", "").replace(".", ""):
            return "official"
    return "secondary"


class WebSearchAgent(BaseAgent):
    agent_id = "web_search"
    name = "Web Search Agent"
    description = "Searches public sustainability reports and BRSR disclosures using DDGS when enabled."
    dependencies = ("research",)
    input_schema = WebSearchInput
    output_schema = WebSearchOutput

    def run(self, payload: WebSearchInput, ctx: AgentContext) -> tuple[WebSearchOutput, list[str], int | None]:
        queries = [q.strip() for q in (payload.queries or ctx.web_queries or ctx.artifacts.get("research", {}).get("suggested_queries", [])) if q and q.strip()]
        company = payload.company or ctx.company

        if not ctx.settings.enable_web_search:
            return (
                WebSearchOutput(
                    results=[],
                    capability_available=False,
                    skipped=True,
                    summary="Web search unavailable (ENABLE_WEB_SEARCH=false); local evidence only.",
                ),
                ["External web search disabled via ENABLE_WEB_SEARCH=false."],
                None,
            )

        if not queries:
            return (
                WebSearchOutput(
                    results=[],
                    capability_available=True,
                    skipped=True,
                    summary="Web search skipped (no non-empty queries or company target provided).",
                ),
                ["No valid search queries or company specified; skipping external search."],
                None,
            )

        collected: list[WebSearchResultItem] = []
        seen_urls: set[str] = set()
        logs: list[str] = []
        error_msg: str | None = None
        retrieved_at = utc_now_iso()

        try:
            from ddgs import DDGS  # type: ignore

            with DDGS() as ddgs:
                for q in queries[:3]:
                    for item in ddgs.text(q, max_results=payload.max_results):
                        url = str(item.get("href") or item.get("link") or "").strip()
                        if not url or url in seen_urls:
                            continue
                        seen_urls.add(url)
                        collected.append(
                            WebSearchResultItem(
                                title=str(item.get("title") or "").strip(),
                                url=url,
                                snippet=str(item.get("body") or "").strip(),
                                published_date=str(item.get("date")).strip() if item.get("date") else None,
                                retrieved_at=retrieved_at,
                                source_tier=_classify_source_tier(url, company),
                            )
                        )
            logs.append(f"Retrieved {len(collected)} unique search result(s) across {min(len(queries), 3)} query(ies).")
        except Exception as exc:
            error_msg = f"{type(exc).__name__}: {exc}"
            logs.append(f"Web search provider error: {error_msg}")
            if payload.raise_on_network_error:
                raise TransientAgentError(f"WebSearch provider failed: {error_msg}") from exc

        ctx.artifacts["web_search_urls"] = [r.url for r in collected]
        return (
            WebSearchOutput(
                results=collected,
                capability_available=True,
                skipped=bool(error_msg and not collected),
                error_message=error_msg,
                summary=(
                    f"Web search skipped after provider error ({error_msg}); 0 results returned."
                    if error_msg and not collected
                    else f"Found {len(collected)} unique public URL(s)."
                ),
            ),
            logs,
            None,
        )

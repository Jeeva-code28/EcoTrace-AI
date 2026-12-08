"""Agent 4: Web Search Agent — searches public ESG disclosures via DDGS when enabled."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent


class WebSearchInput(BaseModel):
    queries: list[str] = Field(default_factory=list)
    max_results: int = 5


class WebSearchResultItem(BaseModel):
    title: str
    url: str
    snippet: str


class WebSearchOutput(BaseModel):
    results: list[WebSearchResultItem] = Field(default_factory=list)
    skipped: bool = False
    summary: str


class WebSearchAgent(BaseAgent):
    agent_id = "web_search"
    name = "Web Search Agent"
    description = "Searches public sustainability reports and BRSR disclosures using DDGS when enabled."
    dependencies = ("research",)
    input_schema = WebSearchInput
    output_schema = WebSearchOutput

    def run(self, payload: WebSearchInput, ctx: AgentContext) -> tuple[WebSearchOutput, list[str], int | None]:
        queries = payload.queries or ctx.web_queries or ctx.artifacts.get("research", {}).get("suggested_queries", [])
        if not ctx.settings.enable_web_search or not queries:
            return (
                WebSearchOutput(
                    results=[],
                    skipped=True,
                    summary="Web search skipped (ENABLE_WEB_SEARCH=false or no queries provided).",
                ),
                ["Web search disabled or no search queries supplied; local evidence only."],
                None,
            )

        collected: list[WebSearchResultItem] = []
        logs: list[str] = []
        try:
            from ddgs import DDGS  # type: ignore

            with DDGS() as ddgs:
                for q in queries[:3]:
                    for item in ddgs.text(q, max_results=payload.max_results):
                        url = str(item.get("href") or item.get("link") or "")
                        if url:
                            collected.append(
                                WebSearchResultItem(
                                    title=str(item.get("title") or ""),
                                    url=url,
                                    snippet=str(item.get("body") or ""),
                                )
                            )
            logs.append(f"Retrieved {len(collected)} search result(s) across {min(len(queries), 3)} query(ies).")
        except Exception as exc:
            logs.append(f"Web search provider unavailable/blocked ({type(exc).__name__}); returning 0 results.")

        ctx.artifacts["web_search_urls"] = [r.url for r in collected]
        return (
            WebSearchOutput(
                results=collected,
                skipped=False,
                summary=f"Found {len(collected)} public URL(s).",
            ),
            logs,
            None,
        )

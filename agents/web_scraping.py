"""Agent 5: Web Scraping Agent — robots.txt-compliant HTML extraction with JS-SPA detection."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent
from core.security import compute_sha256_bytes
from database import new_id
from database.models import DocumentRecord, EvidenceRecord


class WebScrapingInput(BaseModel):
    urls: list[str] = Field(default_factory=list)
    rate_limit_seconds: float = 0.5


class ScrapedPageResult(BaseModel):
    url: str
    status: str
    char_count: int = 0
    warning: str | None = None


class WebScrapingOutput(BaseModel):
    pages: list[ScrapedPageResult] = Field(default_factory=list)
    skipped: bool = False
    summary: str


class WebScrapingAgent(BaseAgent):
    agent_id = "web_scraping"
    name = "Web Scraping Agent"
    description = "Fetches HTML webpages respecting robots.txt and flags JS-rendered pages."
    dependencies = ("web_search",)
    input_schema = WebScrapingInput
    output_schema = WebScrapingOutput

    def run(self, payload: WebScrapingInput, ctx: AgentContext) -> tuple[WebScrapingOutput, list[str], int | None]:
        urls = payload.urls or ctx.web_urls
        if not urls:
            return (
                WebScrapingOutput(pages=[], skipped=True, summary="Web scraping skipped (no URLs supplied)."),
                ["No target URLs supplied for scraping."],
                None,
            )

        results: list[ScrapedPageResult] = []
        logs: list[str] = []

        for idx, url in enumerate(urls[:5]):
            if idx > 0 and payload.rate_limit_seconds > 0:
                time.sleep(payload.rate_limit_seconds)
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"}:
                results.append(ScrapedPageResult(url=url, status="INVALID_URL", warning="Only http/https allowed."))
                continue

            robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
            rp = RobotFileParser()
            allowed = True
            try:
                resp_rb = requests.get(robots_url, timeout=5, headers={"User-Agent": "EcoTraceAI/1.0"})
                if resp_rb.status_code == 200:
                    rp.parse(resp_rb.text.splitlines())
                    allowed = rp.can_fetch("EcoTraceAI", url)
            except Exception:
                allowed = True

            if not allowed:
                results.append(ScrapedPageResult(url=url, status="BLOCKED_BY_ROBOTS", warning="Disallowed by robots.txt."))
                continue

            try:
                resp = requests.get(url, timeout=10, headers={"User-Agent": "EcoTraceAI/1.0"})
                resp.raise_for_status()
                soup = BeautifulSoup(resp.text, "html.parser")
                for tag in soup(["script", "style", "noscript"]):
                    tag.decompose()
                visible_text = " ".join(soup.get_text(" ").split())

                if len(visible_text) < 150 and "<script" in resp.text.lower():
                    results.append(
                        ScrapedPageResult(
                            url=url,
                            status="JS_RENDERING_REQUIRED",
                            char_count=len(visible_text),
                            warning="Page appears client-side JavaScript rendered; lightweight HTML scraper skipped.",
                        )
                    )
                    continue

                if visible_text:
                    content_bytes = visible_text.encode("utf-8")
                    doc_hash = compute_sha256_bytes(content_bytes)
                    if not ctx.repo.get_document_by_hash(doc_hash):
                        doc_id = new_id("doc")
                        doc = DocumentRecord(
                            document_id=doc_id,
                            filename=f"web_{doc_id}.html",
                            original_filename=parsed.netloc + (parsed.path or "/"),
                            file_extension=".html",
                            file_path=url,
                            file_size_bytes=len(content_bytes),
                            file_hash=doc_hash,
                            company=ctx.company,
                            reporting_year=ctx.reporting_year,
                            source_type="secondary",
                            source_url=url,
                            extraction_status="EXTRACTED",
                        )
                        ctx.repo.insert_document(doc)
                        ev = EvidenceRecord(
                            evidence_id=new_id("ev"),
                            document_id=doc_id,
                            company=ctx.company,
                            metric_category="General ESG",
                            reporting_year=ctx.reporting_year,
                            reporting_period=ctx.reporting_period,
                            source_type="secondary",
                            source_url=url,
                            source_document=doc.original_filename,
                            source_text=visible_text[:2000],
                            content_hash=doc_hash,
                            extraction_method="beautifulsoup_html",
                            extraction_confidence=0.72,
                            extraction_timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            document_hash=doc_hash,
                        )
                        ctx.repo.insert_evidence_batch([ev])

                results.append(ScrapedPageResult(url=url, status="EXTRACTED", char_count=len(visible_text)))
                logs.append(f"Scraped {url} ({len(visible_text)} chars).")
            except Exception as exc:
                results.append(ScrapedPageResult(url=url, status="FETCH_ERROR", warning=type(exc).__name__))

        return (
            WebScrapingOutput(pages=results, skipped=False, summary=f"Processed {len(results)} URL(s)."),
            logs,
            None,
        )

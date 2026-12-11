"""Agent 5: Web Scraping Agent — robots.txt-compliant HTML extraction, link/pagination & JS detection."""

from __future__ import annotations

import time
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent, utc_now_iso
from core.security import compute_sha256_bytes
from database import new_id
from database.models import DocumentRecord, EvidenceRecord


class WebScrapingInput(BaseModel):
    urls: list[str] = Field(default_factory=list)
    rate_limit_seconds: float = 0.5
    follow_pagination: bool = True
    max_pages: int = 2
    timeout_seconds: float = 10.0


class ScrapedPageResult(BaseModel):
    url: str
    status: str
    char_count: int = 0
    links_extracted: list[str] = Field(default_factory=list)
    pages_fetched: int = 0
    retrieved_at: str
    warning: str | None = None


class WebScrapingOutput(BaseModel):
    pages: list[ScrapedPageResult] = Field(default_factory=list)
    skipped: bool = False
    summary: str


class WebScrapingAgent(BaseAgent):
    agent_id = "web_scraping"
    name = "Web Scraping Agent"
    description = "Fetches HTML webpages respecting robots.txt, pagination, and flags JS-rendered pages."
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

        for idx, start_url in enumerate(urls[:5]):
            now_ts = utc_now_iso()
            if idx > 0 and payload.rate_limit_seconds > 0:
                time.sleep(payload.rate_limit_seconds)
            parsed = urlparse(start_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                results.append(
                    ScrapedPageResult(
                        url=start_url,
                        status="INVALID_URL",
                        retrieved_at=now_ts,
                        warning="Only valid http/https URLs are allowed.",
                    )
                )
                continue

            robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
            rp = RobotFileParser()
            allowed = True
            try:
                resp_rb = requests.get(robots_url, timeout=min(5.0, payload.timeout_seconds), headers={"User-Agent": "EcoTraceAI/1.0"})
                if resp_rb.status_code == 200:
                    rp.parse(resp_rb.text.splitlines())
                    allowed = rp.can_fetch("EcoTraceAI", start_url)
            except Exception:
                allowed = True

            if not allowed:
                results.append(
                    ScrapedPageResult(
                        url=start_url,
                        status="BLOCKED_BY_ROBOTS",
                        retrieved_at=now_ts,
                        warning="Disallowed by robots.txt.",
                    )
                )
                continue

            # Crawl start_url and optional pagination up to max_pages
            combined_texts: list[str] = []
            extracted_links: list[str] = []
            seen_pages: set[str] = set()
            next_url: str | None = start_url
            page_status = "EXTRACTED"
            warning_msg: str | None = None
            pages_fetched = 0

            while next_url and pages_fetched < max(1, payload.max_pages):
                if next_url in seen_pages:
                    break
                seen_pages.add(next_url)
                if pages_fetched > 0 and payload.rate_limit_seconds > 0:
                    time.sleep(payload.rate_limit_seconds)

                try:
                    resp = requests.get(
                        next_url,
                        timeout=payload.timeout_seconds,
                        headers={"User-Agent": "EcoTraceAI/1.0"},
                    )
                    resp.raise_for_status()
                    pages_fetched += 1
                    soup = BeautifulSoup(resp.text, "html.parser")
                    has_script = bool(soup.find("script"))

                    # Extract relevant hyperlinks before stripping nav/footer
                    next_candidate: str | None = None
                    for a_tag in soup.find_all("a", href=True):
                        abs_link = urljoin(next_url, a_tag["href"].strip())
                        if abs_link.startswith(("http://", "https://")) and abs_link not in extracted_links:
                            extracted_links.append(abs_link)
                        rel_vals = [r.lower() for r in (a_tag.get("rel") or [])]
                        txt_val = (a_tag.get_text(" ") or "").strip().lower()
                        if payload.follow_pagination and ("next" in rel_vals or txt_val in {"next", "next >", "older"}):
                            if abs_link.startswith(("http://", "https://")) and abs_link not in seen_pages:
                                next_candidate = abs_link

                    for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
                        tag.decompose()
                    visible_text = " ".join(soup.get_text(" ").split())

                    if len(visible_text) < 150 and has_script:
                        page_status = "JS_RENDERING_REQUIRED"
                        warning_msg = "Page appears client-side JavaScript rendered; lightweight HTML scraper skipped."
                        break
                    if not visible_text:
                        page_status = "EMPTY_PAGE"
                        warning_msg = "HTTP 200 returned an empty HTML body with no extractable text."
                        break

                    combined_texts.append(visible_text)
                    next_url = next_candidate if payload.follow_pagination else None
                except requests.Timeout:
                    page_status = "TIMEOUT"
                    warning_msg = f"Request timed out after {payload.timeout_seconds}s."
                    break
                except requests.HTTPError as exc:
                    code = exc.response.status_code if exc.response is not None else "HTTP"
                    page_status = "HTTP_ERROR"
                    warning_msg = f"HTTP error status {code}."
                    break
                except Exception as exc:
                    page_status = "FETCH_ERROR"
                    warning_msg = f"{type(exc).__name__}: {exc}"
                    break

            full_text = "\n\n".join(combined_texts).strip()
            if page_status == "EXTRACTED" and full_text:
                content_bytes = full_text.encode("utf-8")
                doc_hash = compute_sha256_bytes(content_bytes)
                if not ctx.repo.get_document_by_hash(doc_hash):
                    doc_id = new_id("doc")
                    doc = DocumentRecord(
                        document_id=doc_id,
                        filename=f"web_{doc_id}.html",
                        original_filename=parsed.netloc + (parsed.path or "/"),
                        file_extension=".html",
                        file_path=start_url,
                        file_size_bytes=len(content_bytes),
                        file_hash=doc_hash,
                        company=ctx.company,
                        reporting_year=ctx.reporting_year,
                        source_type="secondary",
                        source_url=start_url,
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
                        source_url=start_url,
                        source_document=doc.original_filename,
                        source_text=full_text[:2000],
                        content_hash=doc_hash,
                        extraction_method="beautifulsoup_html",
                        extraction_confidence=0.72,
                        extraction_timestamp=now_ts,
                        document_hash=doc_hash,
                    )
                    ctx.repo.insert_evidence_batch([ev])
                logs.append(f"Scraped {start_url} ({len(full_text)} chars, {pages_fetched} page(s)).")
            else:
                logs.append(f"Scrape {start_url} ended with status {page_status}: {warning_msg or ''}")

            results.append(
                ScrapedPageResult(
                    url=start_url,
                    status=page_status,
                    char_count=len(full_text),
                    links_extracted=extracted_links[:25],
                    pages_fetched=pages_fetched,
                    retrieved_at=now_ts,
                    warning=warning_msg,
                )
            )

        return (
            WebScrapingOutput(pages=results, skipped=False, summary=f"Processed {len(results)} URL(s)."),
            logs,
            None,
        )

"""Agent 6: Document Extraction Agent — executes PDF, Excel, and Word extraction pipeline."""

from __future__ import annotations

from pathlib import Path
from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent
from core.exceptions import DuplicateDocumentError


class DocumentExtractionInput(BaseModel):
    file_paths: list[str] = Field(default_factory=list)


class DocumentExtractionOutput(BaseModel):
    processed_documents: int
    skipped_duplicates: int
    evidence_extracted: int
    skipped: bool = False
    summary: str


class DocumentExtractionAgent(BaseAgent):
    agent_id = "document_extraction"
    name = "Document Extraction Agent"
    description = "Extracts structured ESG evidence from PDF, Excel, and Word files."
    dependencies = ("web_scraping",)
    input_schema = DocumentExtractionInput
    output_schema = DocumentExtractionOutput

    def run(
        self, payload: DocumentExtractionInput, ctx: AgentContext
    ) -> tuple[DocumentExtractionOutput, list[str], int | None]:
        paths = [Path(p) for p in payload.file_paths] if payload.file_paths else list(ctx.document_paths)
        if not paths:
            existing_docs = len(ctx.repo.list_documents())
            return (
                DocumentExtractionOutput(
                    processed_documents=0,
                    skipped_duplicates=0,
                    evidence_extracted=0,
                    skipped=True,
                    summary=f"No new local documents queued ({existing_docs} document(s) already indexed).",
                ),
                [f"No new files passed; {existing_docs} document(s) already indexed in SQLite."],
                None,
            )

        from services.document_service import DocumentService

        svc = DocumentService(ctx.settings, ctx.repo)
        processed = 0
        dups = 0
        ev_total = 0
        logs: list[str] = []
        for path in paths:
            try:
                summary = svc.ingest_local_file(
                    path,
                    company=ctx.company,
                    reporting_year=ctx.reporting_year,
                    reporting_period=ctx.reporting_period,
                )
                processed += 1
                ev_total += summary.evidence_count
                logs.append(f"Extracted {summary.evidence_count} evidence items from {path.name}.")
            except DuplicateDocumentError:
                dups += 1
                logs.append(f"Skipped already-indexed duplicate document: {path.name}.")

        return (
            DocumentExtractionOutput(
                processed_documents=processed,
                skipped_duplicates=dups,
                evidence_extracted=ev_total,
                summary=f"Processed {processed} file(s), skipped {dups} duplicate(s), extracted {ev_total} evidence record(s).",
            ),
            logs,
            None,
        )

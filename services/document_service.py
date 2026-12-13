"""Application service for secure document upload, extraction, deduplication, and persistence."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import Settings
from core.exceptions import DuplicateDocumentError, ExtractionError
from core.security import compute_sha256_bytes, compute_sha256_file, safe_resolve_path, validate_upload
from database import EcoTraceRepository, new_id
from database.models import AuditEventRecord, DocumentRecord
from ingestion.document_processor import DocumentProcessor


@dataclass
class DocumentIngestionSummary:
    """Result summary returned after ingesting a document."""

    document: DocumentRecord
    extraction_status: str
    evidence_count: int
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class DocumentService:
    """Orchestrates validated upload storage, extraction, and SQLite persistence."""

    def __init__(self, settings: Settings, repo: EcoTraceRepository) -> None:
        self.settings = settings
        self.repo = repo
        self.processor = DocumentProcessor()

    def ingest_bytes(
        self,
        filename: str,
        data: bytes,
        *,
        company: str | None = None,
        reporting_year: str | None = None,
        reporting_period: str | None = None,
        source_type: str = "uploaded_document",
        source_url: str | None = None,
        facility: str | None = None,
        organisational_boundary: str | None = None,
        document_type: str | None = None,
    ) -> DocumentIngestionSummary:
        """Validate, store, extract, and persist uploaded document bytes."""
        clean_name = validate_upload(filename, len(data), max_upload_mb=self.settings.max_upload_mb)
        file_hash = compute_sha256_bytes(data)
        existing = self.repo.get_document_by_hash(file_hash)
        if existing:
            raise DuplicateDocumentError(
                f"Duplicate document detected: '{clean_name}' matches existing "
                f"'{existing['original_filename']}' ({existing['document_id']})."
            )

        self.settings.ensure_runtime_directories()
        doc_id = new_id("doc")
        ext = Path(clean_name).suffix.lower()
        stored_filename = f"{doc_id}_{clean_name}"
        dest_path = safe_resolve_path(self.settings.uploads_dir, stored_filename)
        dest_path.write_bytes(data)

        return self._process_and_persist(
            doc_id=doc_id,
            stored_filename=stored_filename,
            original_filename=clean_name,
            ext=ext,
            file_path=dest_path,
            size_bytes=len(data),
            file_hash=file_hash,
            company=company,
            reporting_year=reporting_year,
            reporting_period=reporting_period,
            source_type=source_type,
            source_url=source_url,
            facility=facility,
            organisational_boundary=organisational_boundary,
            document_type=document_type,
        )

    def ingest_local_file(
        self,
        source_path: Path,
        *,
        company: str | None = None,
        reporting_year: str | None = None,
        reporting_period: str | None = None,
        source_type: str = "uploaded_document",
        source_url: str | None = None,
        facility: str | None = None,
        organisational_boundary: str | None = None,
        document_type: str | None = None,
    ) -> DocumentIngestionSummary:
        """Ingest an existing local file (e.g. demo or CLI document) safely."""
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise ExtractionError(f"Missing document file: {path}")

        size_bytes = path.stat().st_size
        clean_name = validate_upload(path.name, size_bytes, max_upload_mb=self.settings.max_upload_mb)
        file_hash = compute_sha256_file(path)
        existing = self.repo.get_document_by_hash(file_hash)
        if existing:
            raise DuplicateDocumentError(
                f"Duplicate document detected: '{clean_name}' matches existing "
                f"'{existing['original_filename']}' ({existing['document_id']})."
            )

        self.settings.ensure_runtime_directories()
        doc_id = new_id("doc")
        ext = Path(clean_name).suffix.lower()
        stored_filename = f"{doc_id}_{clean_name}"
        dest_path = safe_resolve_path(self.settings.uploads_dir, stored_filename)
        shutil.copy2(path, dest_path)

        return self._process_and_persist(
            doc_id=doc_id,
            stored_filename=stored_filename,
            original_filename=clean_name,
            ext=ext,
            file_path=dest_path,
            size_bytes=size_bytes,
            file_hash=file_hash,
            company=company,
            reporting_year=reporting_year,
            reporting_period=reporting_period,
            source_type=source_type,
            source_url=source_url,
            facility=facility,
            organisational_boundary=organisational_boundary,
            document_type=document_type,
        )

    def _process_and_persist(
        self,
        *,
        doc_id: str,
        stored_filename: str,
        original_filename: str,
        ext: str,
        file_path: Path,
        size_bytes: int,
        file_hash: str,
        company: str | None,
        reporting_year: str | None,
        reporting_period: str | None,
        source_type: str,
        source_url: str | None,
        facility: str | None = None,
        organisational_boundary: str | None = None,
        document_type: str | None = None,
    ) -> DocumentIngestionSummary:
        meta_init = {
            k: v
            for k, v in {
                "facility": facility,
                "organisational_boundary": organisational_boundary,
                "document_type": document_type or source_type,
            }.items()
            if v
        }
        doc = DocumentRecord(
            document_id=doc_id,
            filename=stored_filename,
            original_filename=original_filename,
            file_extension=ext,
            file_path=str(file_path),
            file_size_bytes=size_bytes,
            file_hash=file_hash,
            company=company,
            reporting_year=reporting_year,
            reporting_period=reporting_period,
            source_type=source_type,
            source_url=source_url,
            extraction_status="PROCESSING",
            metadata=meta_init,
        )
        self.repo.insert_document(doc)

        existing_hashes = {
            row["content_hash"] for row in self.repo.list_evidence(limit=10000) if row.get("content_hash")
        }
        try:
            processed = self.processor.process(doc, file_path, existing_content_hashes=existing_hashes)
        except Exception as exc:
            self.repo.update_document_status(doc_id, "FAILED")
            raise ExtractionError(f"Extraction failed for '{original_filename}': {exc}") from exc

        inserted = self.repo.insert_evidence_batch(processed.evidence_records)
        self.repo.update_document_status(
            doc_id,
            processed.extraction_status,
            page_count=processed.page_count,
        )
        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                event_type="DOCUMENT_INGESTED",
                actor="document_service",
                entity_type="document",
                entity_id=doc_id,
                summary=(
                    f"Ingested '{original_filename}' ({processed.extraction_status}); "
                    f"extracted {inserted} evidence record(s)."
                ),
                payload={"warnings": processed.warnings, "metadata": processed.metadata},
            )
        )
        updated_doc = doc.model_copy(
            update={"extraction_status": processed.extraction_status, "page_count": processed.page_count}
        )
        return DocumentIngestionSummary(
            document=updated_doc,
            extraction_status=processed.extraction_status,
            evidence_count=inserted,
            warnings=processed.warnings,
            metadata=processed.metadata,
        )

    def reprocess_document(self, document_id: str) -> DocumentIngestionSummary:
        """Re-run document extraction for an existing indexed file on disk without duplicating hash entries."""
        import json

        row = self.repo.get_document(document_id)
        if not row:
            raise ExtractionError(f"Document '{document_id}' not found.")
        file_path = Path(row["file_path"])
        if not file_path.exists():
            raise ExtractionError(f"Stored source file is no longer available on disk: {file_path.name}")

        meta = json.loads(row.get("metadata_json") or "{}")
        doc = DocumentRecord(
            document_id=row["document_id"],
            filename=row["filename"],
            original_filename=row["original_filename"],
            file_extension=row["file_extension"],
            file_path=row["file_path"],
            file_size_bytes=int(row["file_size_bytes"]),
            file_hash=row["file_hash"],
            company=row.get("company"),
            reporting_year=row.get("reporting_year"),
            reporting_period=row.get("reporting_period"),
            source_type=row.get("source_type") or "uploaded_document",
            source_url=row.get("source_url"),
            extraction_status="PROCESSING",
            metadata=meta,
        )
        existing_hashes = {
            r["content_hash"]
            for r in self.repo.list_evidence(limit=10000)
            if r.get("content_hash") and r.get("document_id") != document_id
        }
        processed = self.processor.process(doc, file_path, existing_content_hashes=existing_hashes)
        with self.repo.db.transaction() as conn:
            conn.execute("DELETE FROM evidence WHERE document_id = ?;", (document_id,))
        inserted = self.repo.insert_evidence_batch(processed.evidence_records)
        self.repo.update_document_status(document_id, processed.extraction_status, page_count=processed.page_count)
        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                event_type="DOCUMENT_REPROCESSED",
                actor="document_service",
                entity_type="document",
                entity_id=document_id,
                summary=f"Reprocessed '{doc.original_filename}' ({processed.extraction_status}); extracted {inserted} evidence record(s).",
                payload={"warnings": processed.warnings, "metadata": processed.metadata},
            )
        )
        return DocumentIngestionSummary(
            document=doc.model_copy(update={"extraction_status": processed.extraction_status, "page_count": processed.page_count}),
            extraction_status=processed.extraction_status,
            evidence_count=inserted,
            warnings=processed.warnings,
            metadata=processed.metadata,
        )

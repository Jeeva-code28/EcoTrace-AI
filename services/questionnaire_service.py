"""Dynamic questionnaire import, batched Hybrid RAG answering, abstention, and safe CSV export."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import openpyxl

from core.config import Settings
from core.exceptions import ValidationError
from core.security import compute_sha256_bytes, sanitize_csv_cell
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import AnswerRecord, AuditEventRecord, QuestionRecord, QuestionnaireRecord
from retrieval import HybridRetriever, RetrievalFilters, SemanticQuestionMapper
from services.evidence_service import format_source_reference
from services.llm_service import GeminiClientService

_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "question_id": ("question_id", "qid", "id", "question code"),
    "category": ("category", "esg_category", "pillar", "domain"),
    "subcategory": ("subcategory", "sub_category", "topic"),
    "metric_id": ("metric_id", "indicator_id"),
    "metric_name": ("metric_name", "metric", "indicator"),
    "question_type": ("question_type", "type"),
    "question_text": ("question_text", "question", "prompt", "disclosure_question"),
    "expected_response_type": ("expected_response_type", "response_type"),
    "expected_unit": ("expected_unit", "unit"),
    "suggested_evidence": ("suggested_evidence", "evidence_hint"),
    "reporting_period": ("reporting_period", "period", "year"),
    "facility_or_boundary": ("facility_or_boundary", "facility", "boundary"),
    "applicability": ("applicability",),
    "priority": ("priority",),
    "difficulty": ("difficulty",),
}

ABSTENTION_TEXT = "No supporting evidence found in indexed documents."


@dataclass
class RowImportError:
    row_number: int
    question_id: str | None
    message: str


@dataclass
class QuestionnaireImportResult:
    questionnaire_id: str
    name: str
    imported_count: int
    error_count: int
    row_errors: list[RowImportError] = field(default_factory=list)
    categories: dict[str, int] = field(default_factory=dict)


@dataclass
class QuestionnaireBatchResult:
    questionnaire_id: str
    processed_count: int
    verified_or_review_count: int
    insufficient_count: int
    batch_count: int
    retrieval_mode: str
    total_tokens_used: int


def _normalize_header_map(headers: list[str]) -> dict[str, str]:
    lowered = {h.strip().lower(): h for h in headers if h}
    resolved: dict[str, str] = {}
    for target_field, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in lowered:
                resolved[target_field] = lowered[alias]
                break
    return resolved


def _read_csv_rows(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = data.decode(enc)
            reader = csv.DictReader(io.StringIO(text))
            headers = list(reader.fieldnames or [])
            return headers, [dict(r) for r in reader]
        except UnicodeDecodeError:
            continue
    raise ValidationError("Unable to decode CSV file using UTF-8 or Latin-1.")


def _read_xlsx_rows(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            raw_headers = [str(c).strip() if c is not None else "" for c in next(rows_iter)]
        except StopIteration:
            return [], []
        parsed: list[dict[str, str]] = []
        for row in rows_iter:
            if not any(cell is not None and str(cell).strip() != "" for cell in row):
                continue
            row_dict = {
                raw_headers[i]: (str(row[i]).strip() if i < len(row) and row[i] is not None else "")
                for i in range(len(raw_headers))
                if raw_headers[i]
            }
            parsed.append(row_dict)
        return [h for h in raw_headers if h], parsed
    finally:
        wb.close()


class QuestionnaireService:
    """Handles dynamic questionnaire ingestion, semantic mapping, batched Hybrid RAG, and exports."""

    def __init__(
        self,
        settings: Settings,
        db: DatabaseManager,
        repo: EcoTraceRepository,
        *,
        enable_semantic: bool = True,
    ) -> None:
        self.settings = settings
        self.db = db
        self.repo = repo
        self.retriever = HybridRetriever(settings, db, repo, enable_semantic=enable_semantic)
        self.mapper = SemanticQuestionMapper(self.retriever.embeddings if enable_semantic else None)
        self.llm = GeminiClientService(settings)
        self.enable_semantic = enable_semantic

    def import_bytes(
        self,
        filename: str,
        data: bytes,
        *,
        name: str | None = None,
        company: str | None = None,
        reporting_period: str | None = None,
    ) -> QuestionnaireImportResult:
        """Import CSV or XLSX questionnaire dynamically, validating every row without silent drops."""
        ext = Path(filename).suffix.lower()
        if ext == ".csv":
            headers, raw_rows = _read_csv_rows(data)
        elif ext in {".xlsx", ".xlsm"}:
            headers, raw_rows = _read_xlsx_rows(data)
        else:
            raise ValidationError(f"Unsupported questionnaire format '{ext}'. Expected CSV or XLSX.")

        if not raw_rows:
            raise ValidationError("Questionnaire file contains no data rows.")

        col_map = _normalize_header_map(headers)
        if "question_text" not in col_map:
            raise ValidationError(
                f"Could not locate question text column in headers: {headers}"
            )

        qnr_id = new_id("qnr")
        qnr_name = name or Path(filename).stem
        valid_questions: list[QuestionRecord] = []
        row_errors: list[RowImportError] = []
        seen_qids: set[str] = set()
        cat_counts: dict[str, int] = {}

        for idx, raw in enumerate(raw_rows, start=2):  # 1-based CSV with header row 1
            def _val(field_name: str) -> str | None:
                src_col = col_map.get(field_name)
                if not src_col:
                    return None
                v = (raw.get(src_col) or "").strip()
                return v or None

            q_text = _val("question_text")
            raw_qid = _val("question_id")
            if not q_text:
                row_errors.append(RowImportError(idx, raw_qid, "Missing question_text."))
                continue

            qid = raw_qid or f"Q-{idx - 1:04d}"
            if qid in seen_qids:
                row_errors.append(RowImportError(idx, qid, f"Duplicate question_id '{qid}'."))
                continue
            seen_qids.add(qid)

            category = _val("category") or "General ESG"
            cat_counts[category] = cat_counts.get(category, 0) + 1
            metric_hint = _val("metric_name")
            expected_unit = _val("expected_unit")

            mapping = self.mapper.map_question(
                q_text,
                hint_metric_name=metric_hint,
                expected_unit=expected_unit,
                use_embeddings=False,  # fast rule mapping during import; deep semantic during workflow
            )

            valid_questions.append(
                QuestionRecord(
                    questionnaire_id=qnr_id,
                    question_id=qid,
                    category=category,
                    subcategory=_val("subcategory"),
                    metric_id=_val("metric_id"),
                    metric_name=metric_hint,
                    question_type=_val("question_type"),
                    question_text=q_text,
                    expected_response_type=_val("expected_response_type"),
                    expected_unit=expected_unit,
                    suggested_evidence=_val("suggested_evidence"),
                    reporting_period=_val("reporting_period"),
                    facility_or_boundary=_val("facility_or_boundary"),
                    applicability=_val("applicability"),
                    priority=_val("priority"),
                    difficulty=_val("difficulty"),
                    mapped_metric=mapping.mapped_metric,
                    framework_indicator=mapping.framework_indicator,
                )
            )

        if not valid_questions:
            raise ValidationError("No valid questions remained after row validation.")

        meta_dict: dict[str, Any] = {"source_headers": headers, "row_error_count": len(row_errors)}
        if company and company.strip():
            meta_dict["company"] = company.strip()
        if reporting_period and reporting_period.strip():
            meta_dict["reporting_period"] = reporting_period.strip()

        qnr_record = QuestionnaireRecord(
            questionnaire_id=qnr_id,
            name=qnr_name,
            source_filename=Path(filename).name,
            file_hash=compute_sha256_bytes(data),
            total_questions=len(valid_questions),
            metadata=meta_dict,
        )
        self.repo.create_questionnaire_with_questions(qnr_record, valid_questions)
        self.repo.log_audit_event(
            AuditEventRecord(
                event_id=new_id("evt"),
                event_type="QUESTIONNAIRE_IMPORTED",
                actor="questionnaire_service",
                entity_type="questionnaire",
                entity_id=qnr_id,
                summary=f"Imported {len(valid_questions)} questions from '{Path(filename).name}' ({len(row_errors)} row error(s)).",
                payload={"categories": cat_counts},
            )
        )
        return QuestionnaireImportResult(
            questionnaire_id=qnr_id,
            name=qnr_name,
            imported_count=len(valid_questions),
            error_count=len(row_errors),
            row_errors=row_errors,
            categories=cat_counts,
        )

    def add_manual_question(
        self,
        *,
        question_text: str,
        category: str = "Environmental",
        question_id: str | None = None,
        expected_unit: str | None = None,
        questionnaire_id: str | None = None,
        company: str | None = None,
        reporting_period: str | None = None,
    ) -> tuple[str, QuestionRecord]:
        """Add a single manually entered ESG question."""
        if not question_text.strip():
            raise ValidationError("Manual question text cannot be empty.")

        qnr_id = questionnaire_id or new_id("qnr")
        qid = question_id or f"MANUAL-{new_id('q')[-6:].upper()}"
        mapping = self.mapper.map_question(question_text, expected_unit=expected_unit, use_embeddings=False)
        q = QuestionRecord(
            questionnaire_id=qnr_id,
            question_id=qid,
            category=category,
            question_text=question_text.strip(),
            expected_unit=expected_unit,
            mapped_metric=mapping.mapped_metric,
            framework_indicator=mapping.framework_indicator,
        )
        if questionnaire_id is None:
            meta_dict: dict[str, Any] = {}
            if company and company.strip():
                meta_dict["company"] = company.strip()
            if reporting_period and reporting_period.strip():
                meta_dict["reporting_period"] = reporting_period.strip()
            self.repo.create_questionnaire_with_questions(
                QuestionnaireRecord(
                    questionnaire_id=qnr_id,
                    name=f"Manual Questions ({company.strip()})" if company and company.strip() else "Manual Questions",
                    total_questions=1,
                    metadata=meta_dict,
                ),
                [q],
            )
        else:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO questions (
                        questionnaire_id, question_id, category, question_text,
                        expected_unit, mapped_metric, framework_indicator
                    ) VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (qnr_id, q.question_id, q.category, q.question_text, q.expected_unit, q.mapped_metric, q.framework_indicator),
                )
                conn.execute(
                    """
                    UPDATE questionnaires
                    SET total_questions = (SELECT COUNT(*) FROM questions WHERE questionnaire_id = ?),
                        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE questionnaire_id = ?;
                    """,
                    (qnr_id, qnr_id),
                )
        return qnr_id, q

    def process_questionnaire(
        self,
        questionnaire_id: str,
        *,
        workflow_run_id: str | None = None,
        filters: RetrievalFilters | None = None,
        batch_size: int = 35,
        max_questions: int | None = None,
        use_llm: bool = False,
        only_incomplete: bool = False,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> QuestionnaireBatchResult:
        """Process questionnaire in batches using semantic mapping + Hybrid RAG + strict abstention."""
        questions = self.repo.list_questions(questionnaire_id)
        if not questions:
            raise ValidationError(f"No questions found for questionnaire '{questionnaire_id}'.")

        existing_rows = {r["id"]: r for r in self.get_questionnaire_answers(questionnaire_id)}
        filtered_questions = []
        for q in questions:
            prev = existing_rows.get(int(q["id"]), {})
            if prev.get("is_locked"):
                continue
            if only_incomplete and prev.get("answer_status") in {"VERIFIED", "NEEDS_REVIEW", "CALCULATED", "CONFLICT_DETECTED"}:
                continue
            filtered_questions.append(q)

        questions = filtered_questions[:max_questions] if max_questions is not None else filtered_questions
        total = len(questions)
        if total == 0:
            return QuestionnaireBatchResult(
                questionnaire_id=questionnaire_id,
                processed_count=0,
                verified_or_review_count=0,
                insufficient_count=0,
                batch_count=0,
                retrieval_mode="none",
                total_tokens_used=0,
            )

        verified_or_review = 0
        insufficient = 0
        tokens_total = 0
        modes_used: set[str] = set()
        batch_count = 0

        for start_idx in range(0, total, max(1, batch_size)):
            batch = questions[start_idx : start_idx + max(1, batch_size)]
            batch_count += 1
            if self.enable_semantic and self.retriever.embeddings.is_available:
                map_inputs = [f"{q.get('metric_name') or ''} {q['question_text']}".strip() for q in batch]
                self.retriever.embeddings.embed_texts(map_inputs, batch_size=32)
            for offset, q in enumerate(batch, start=1):
                mapping = self.mapper.map_question(
                    q["question_text"],
                    hint_metric_name=q.get("metric_name"),
                    expected_unit=q.get("expected_unit"),
                    use_embeddings=self.enable_semantic,
                )
                effective_metric = mapping.mapped_metric or q.get("metric_name")
                search_query = f"{effective_metric or ''} {q['question_text']}".strip()
                rag_res = self.retriever.search(
                    search_query,
                    filters=filters,
                    expected_metric=effective_metric,
                    limit=5,
                )
                modes_used.add(rag_res.retrieval_mode)

                answer_record = self._build_grounded_answer(
                    q=q,
                    mapped_metric=effective_metric,
                    mapping_method=mapping.method,
                    candidates=rag_res.candidates,
                    retrieval_mode=rag_res.retrieval_mode,
                    workflow_run_id=workflow_run_id,
                    use_llm=use_llm,
                )
                if answer_record.status in {"VERIFIED", "NEEDS_REVIEW", "CALCULATED"}:
                    verified_or_review += 1
                else:
                    insufficient += 1
                tokens_total += int(answer_record.retrieval_info.get("token_usage") or 0)
                self.repo.upsert_answer(answer_record)

                if progress_callback:
                    progress_callback(start_idx + offset, total)

        mode_label = "hybrid (FTS5 + FastEmbed)" if any("hybrid" in m for m in modes_used) else "keyword (FTS5)"
        return QuestionnaireBatchResult(
            questionnaire_id=questionnaire_id,
            processed_count=total,
            verified_or_review_count=verified_or_review,
            insufficient_count=insufficient,
            batch_count=batch_count,
            retrieval_mode=mode_label,
            total_tokens_used=tokens_total,
        )

    def _build_grounded_answer(
        self,
        *,
        q: dict[str, Any],
        mapped_metric: str | None,
        mapping_method: str,
        candidates: list[Any],
        retrieval_mode: str,
        workflow_run_id: str | None,
        use_llm: bool,
    ) -> AnswerRecord:
        # Strict abstention threshold + specific metric term check to prevent false positives
        metric_focus = str(q.get("metric_name") or mapped_metric or "").lower()
        generic_words = {
            "total", "number", "average", "emissions", "gas", "greenhouse", "consumption",
            "energy", "water", "esg", "board", "matters", "and", "or", "for", "the", "of",
            "on", "in", "by", "to", "with", "from", "rate", "share", "percentage", "reported",
        }
        focus_tokens = [
            tok for tok in metric_focus.replace("-", " ").split()
            if len(tok) >= 4 and tok not in generic_words
        ]

        filtered_hits = []
        for c in candidates:
            if c.final_score < 0.28:
                continue
            if focus_tokens:
                ev_haystack = (
                    f"{c.row.get('metric_name') or ''} {c.row.get('source_text') or ''}"
                ).lower()
                if not any(
                    (ft in ev_haystack or (len(ft) >= 5 and ft[:5] in ev_haystack))
                    for ft in focus_tokens
                ):
                    continue
            filtered_hits.append(c)

        strong_hits = filtered_hits
        if not strong_hits:
            return AnswerRecord(
                answer_id=new_id("ans"),
                question_pk=int(q["id"]),
                workflow_run_id=workflow_run_id,
                answer_text=ABSTENTION_TEXT,
                mapped_metric=mapped_metric,
                evidence_ids=[],
                source_document=None,
                source_reference=None,
                reporting_period=q.get("reporting_period"),
                retrieval_info={
                    "retrieval_mode": retrieval_mode,
                    "mapping_method": mapping_method,
                    "candidate_count": 0,
                },
                confidence=0.0,
                status="INSUFFICIENT_EVIDENCE",
                is_calculated=False,
            )

        top = strong_hits[0]
        ev_ids = [c.evidence_id for c in strong_hits]
        refs = [f"{format_source_reference(c.row)} [{c.evidence_id}]" for c in strong_hits]
        top_doc = str(top.row.get("source_document") or "")
        top_period = top.row.get("reporting_period") or top.row.get("reporting_year")
        top_conf = float(top.final_score)
        token_usage = 0
        answer_text: str | None = None
        # Never auto-mark AI/RAG output VERIFIED; require citation pass + human review
        status = "NEEDS_REVIEW"

        if use_llm and self.llm.is_available:
            llm_res = self.llm.synthesize_grounded_answer(
                question_text=q["question_text"],
                expected_unit=q.get("expected_unit"),
                evidence_snippets=[c.row for c in strong_hits],
            )
            token_usage = llm_res.token_usage or 0
            if llm_res.parsed is not None:
                if not llm_res.parsed.sufficient_evidence:
                    return AnswerRecord(
                        answer_id=new_id("ans"),
                        question_pk=int(q["id"]),
                        workflow_run_id=workflow_run_id,
                        answer_text=ABSTENTION_TEXT,
                        mapped_metric=mapped_metric,
                        evidence_ids=[],
                        retrieval_info={
                            "retrieval_mode": retrieval_mode,
                            "mapping_method": mapping_method,
                            "llm_abstained": True,
                            "token_usage": token_usage,
                        },
                        confidence=0.0,
                        status="INSUFFICIENT_EVIDENCE",
                    )
                valid_cited = [eid for eid in llm_res.parsed.cited_evidence_ids if eid in ev_ids]
                if valid_cited:
                    ev_ids = valid_cited
                    answer_text = llm_res.parsed.answer_text
                elif not llm_res.parsed.cited_evidence_ids:
                    answer_text = llm_res.parsed.answer_text

        if not answer_text:
            snippet = " ".join(str(top.row.get("source_text") or "").split())[:650]
            answer_text = f"Evidence indicates: {snippet}"

        return AnswerRecord(
            answer_id=new_id("ans"),
            question_pk=int(q["id"]),
            workflow_run_id=workflow_run_id,
            answer_text=answer_text,
            mapped_metric=mapped_metric,
            evidence_ids=ev_ids,
            source_document=top_doc,
            source_reference="; ".join(refs),
            reporting_period=str(top_period) if top_period else None,
            retrieval_info={
                "retrieval_mode": retrieval_mode,
                "mapping_method": mapping_method,
                "candidate_count": len(strong_hits),
                "top_score": top_conf,
                "citation_verified": bool(ev_ids and refs),
                "token_usage": token_usage,
            },
            confidence=round(top_conf, 4),
            status=status,
            is_calculated=False,
        )

    def get_questionnaire_answers(self, questionnaire_id: str) -> list[dict[str, Any]]:
        """Retrieve latest answer joined with every question in a questionnaire."""
        sql = """
            SELECT
                q.*,
                a.answer_id,
                a.workflow_run_id,
                a.answer_text,
                a.mapped_metric AS answer_mapped_metric,
                a.evidence_ids_json,
                a.source_document,
                a.source_reference,
                a.reporting_period AS answer_period,
                a.retrieval_info_json,
                a.confidence,
                a.status AS answer_status,
                a.is_calculated,
                a.is_locked,
                a.updated_at AS answer_updated_at
            FROM questions q
            LEFT JOIN answers a ON a.answer_id = (
                SELECT a2.answer_id
                FROM answers a2
                WHERE a2.question_pk = q.id
                ORDER BY a2.created_at DESC, a2.rowid DESC
                LIMIT 1
            )
            WHERE q.questionnaire_id = ?
            ORDER BY q.id ASC;
        """
        with self.db.transaction() as conn:
            rows = conn.execute(sql, (questionnaire_id,)).fetchall()
        return [dict(r) for r in rows]

    def export_answers_csv(self, questionnaire_id: str, *, approval_scope: str = "ALL") -> str:
        """Export answered questionnaire safely with formula-injection neutralization."""
        rows = self.get_questionnaire_answers(questionnaire_id)
        if approval_scope == "VERIFIED_ONLY":
            rows = [r for r in rows if r.get("answer_status") == "VERIFIED"]
        output = io.StringIO()
        fieldnames = [
            "question_id",
            "category",
            "subcategory",
            "metric_name",
            "mapped_metric",
            "question_text",
            "expected_unit",
            "answer_text",
            "status",
            "confidence",
            "evidence_ids",
            "source_document",
            "source_reference",
            "reporting_period",
            "retrieval_mode",
        ]
        writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            retrieval_info = json.loads(row.get("retrieval_info_json") or "{}")
            ev_ids = json.loads(row.get("evidence_ids_json") or "[]")
            writer.writerow(
                {
                    "question_id": sanitize_csv_cell(row.get("question_id")),
                    "category": sanitize_csv_cell(row.get("category")),
                    "subcategory": sanitize_csv_cell(row.get("subcategory")),
                    "metric_name": sanitize_csv_cell(row.get("metric_name")),
                    "mapped_metric": sanitize_csv_cell(
                        row.get("answer_mapped_metric") or row.get("mapped_metric")
                    ),
                    "question_text": sanitize_csv_cell(row.get("question_text")),
                    "expected_unit": sanitize_csv_cell(row.get("expected_unit")),
                    "answer_text": sanitize_csv_cell(row.get("answer_text") or ABSTENTION_TEXT),
                    "status": sanitize_csv_cell(row.get("answer_status") or "INSUFFICIENT_EVIDENCE"),
                    "confidence": sanitize_csv_cell(row.get("confidence") or 0.0),
                    "evidence_ids": sanitize_csv_cell("; ".join(ev_ids)),
                    "source_document": sanitize_csv_cell(row.get("source_document")),
                    "source_reference": sanitize_csv_cell(row.get("source_reference")),
                    "reporting_period": sanitize_csv_cell(row.get("answer_period")),
                    "retrieval_mode": sanitize_csv_cell(retrieval_info.get("retrieval_mode")),
                }
            )
        return output.getvalue()

    def export_answers_xlsx(self, questionnaire_id: str, *, approval_scope: str = "ALL") -> bytes:
        """Export answered questionnaire as an Excel (.xlsx) workbook with formula neutralization."""
        rows = self.get_questionnaire_answers(questionnaire_id)
        if approval_scope == "VERIFIED_ONLY":
            rows = [r for r in rows if r.get("answer_status") == "VERIFIED"]
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "ESG_Questionnaire"
        headers = [
            "Question ID",
            "Category",
            "Subcategory",
            "Metric",
            "Question",
            "Expected Unit",
            "Answer",
            "Status",
            "Confidence",
            "Evidence IDs",
            "Source Document",
            "Source Reference",
            "Reporting Period",
            "Retrieval Mode",
        ]
        ws.append(headers)
        for row in rows:
            retrieval_info = json.loads(row.get("retrieval_info_json") or "{}")
            ev_ids = json.loads(row.get("evidence_ids_json") or "[]")
            ws.append(
                [
                    sanitize_csv_cell(row.get("question_id")),
                    sanitize_csv_cell(row.get("category")),
                    sanitize_csv_cell(row.get("subcategory")),
                    sanitize_csv_cell(row.get("answer_mapped_metric") or row.get("mapped_metric")),
                    sanitize_csv_cell(row.get("question_text")),
                    sanitize_csv_cell(row.get("expected_unit")),
                    sanitize_csv_cell(row.get("answer_text") or ABSTENTION_TEXT),
                    sanitize_csv_cell(row.get("answer_status") or "INSUFFICIENT_EVIDENCE"),
                    float(row.get("confidence") or 0.0),
                    sanitize_csv_cell("; ".join(ev_ids)),
                    sanitize_csv_cell(row.get("source_document")),
                    sanitize_csv_cell(row.get("source_reference")),
                    sanitize_csv_cell(row.get("answer_period")),
                    sanitize_csv_cell(retrieval_info.get("retrieval_mode")),
                ]
            )
        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()

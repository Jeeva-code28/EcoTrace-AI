"""Stage 3 unit tests for FTS5 keyword retrieval, deduplication, semantic mapping, and abstention."""

from __future__ import annotations

from pathlib import Path

from core.config import Settings
from core.security import compute_sha256_bytes
from database import DatabaseManager, EcoTraceRepository, new_id
from database.models import DocumentRecord, EvidenceRecord
from retrieval import (
    HybridRetriever,
    KeywordRetriever,
    RetrievalCandidate,
    RetrievalFilters,
    SemanticQuestionMapper,
    rerank_and_deduplicate,
)


def _seed_sample_evidence(tmp_path: Path) -> tuple[Settings, DatabaseManager, EcoTraceRepository]:
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="",
        ENABLE_LLM=False,
        DATABASE_PATH=str(tmp_path / "rag_unit.db"),
        FASTEMBED_CACHE_PATH=str(tmp_path / "model_cache"),
    )
    db = DatabaseManager(settings.resolved_database_path)
    db.apply_migrations()
    repo = EcoTraceRepository(db)

    doc = DocumentRecord(
        document_id=new_id("doc"),
        filename="green_corp_2024.pdf",
        original_filename="green_corp_2024.pdf",
        file_extension=".pdf",
        file_path=str(tmp_path / "green_corp_2024.pdf"),
        file_size_bytes=512,
        file_hash=compute_sha256_bytes(b"green_corp_2024"),
        company="GreenCorp",
        reporting_year="2024",
    )
    repo.insert_document(doc)

    txt1 = "GreenCorp purchased grid electricity consumption totaled 14,500 MWh in FY 2024."
    txt2 = "GreenCorp Scope 1 direct GHG emissions from stationary diesel generators were 620 tCO2e in FY 2024."
    ev1 = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        company="GreenCorp",
        metric_name="Electricity consumption",
        metric_category="Environmental",
        value_raw="14,500",
        value_numeric="14500",
        unit="MWh",
        reporting_year="2024",
        reporting_period="FY 2024",
        source_type="primary",
        source_document="green_corp_2024.pdf",
        page_number=12,
        source_text=txt1,
        content_hash=compute_sha256_bytes(txt1.encode()),
        extraction_method="pypdf_digital",
        extraction_confidence=0.9,
        document_hash=doc.file_hash,
    )
    ev_dup = ev1.model_copy(update={"evidence_id": new_id("ev"), "page_number": 15, "is_duplicate": True})
    ev2 = EvidenceRecord(
        evidence_id=new_id("ev"),
        document_id=doc.document_id,
        company="GreenCorp",
        metric_name="Scope 1 GHG emissions",
        metric_category="Environmental",
        value_raw="620",
        value_numeric="620",
        unit="tCO2e",
        reporting_year="2024",
        reporting_period="FY 2024",
        source_type="primary",
        source_document="green_corp_2024.pdf",
        page_number=18,
        source_text=txt2,
        content_hash=compute_sha256_bytes(txt2.encode()),
        extraction_method="pypdf_digital",
        extraction_confidence=0.92,
        document_hash=doc.file_hash,
    )
    repo.insert_evidence_batch([ev1, ev_dup, ev2])
    return settings, db, repo


def test_semantic_mapping_equivalence_and_guardrail() -> None:
    mapper = SemanticQuestionMapper(embeddings=None)
    q1 = mapper.map_question("What is the total electricity consumption?", expected_unit="MWh", use_embeddings=False)
    q2 = mapper.map_question("Disclose the organisation's purchased electricity usage.", expected_unit="MWh", use_embeddings=False)
    q3 = mapper.map_question("Report electrical energy consumed during the reporting year.", expected_unit="kWh", use_embeddings=False)

    assert q1.mapped_metric == "Electricity consumption"
    assert q2.mapped_metric == "Electricity consumption"
    assert q3.mapped_metric == "Electricity consumption"

    # Unit guardrail prevents water question with KL unit from mapping to electricity
    water_q = mapper.map_question("What is the total water consumption?", expected_unit="KL", use_embeddings=False)
    assert water_q.mapped_metric != "Electricity consumption"
    assert water_q.mapped_metric == "Water consumption"


def test_keyword_retrieval_filters_and_deduplication(tmp_path: Path) -> None:
    settings, db, repo = _seed_sample_evidence(tmp_path)
    kw = KeywordRetriever(db)
    hits = kw.search("What was the purchased electricity consumption?", filters=RetrievalFilters(company="GreenCorp"))
    assert len(hits) >= 1
    assert any(h.row["metric_name"] == "Electricity consumption" for h in hits)

    # Company filter mismatch returns 0
    empty_hits = kw.search("electricity", filters=RetrievalFilters(company="OtherCorp"))
    assert empty_hits == []

    # Deduplication suppresses is_duplicate / identical content_hash
    hybrid = HybridRetriever(settings, db, repo, enable_semantic=False)
    res = hybrid.search("electricity consumption", expected_metric="Electricity consumption", limit=5)
    elec_hits = [c for c in res.candidates if c.row["metric_name"] == "Electricity consumption"]
    assert len(elec_hits) == 1
    assert res.retrieval_mode == "keyword (FTS5)"


def test_fastembed_hybrid_semantic_retrieval(tmp_path: Path) -> None:
    """Verify real local FastEmbed ONNX semantic search + FTS5 hybrid ranking."""
    settings, db, repo = _seed_sample_evidence(tmp_path)
    # Point cache to project Drive D cached model so test runs offline from local cache
    project_cache = Path(__file__).resolve().parents[2] / "data" / "processed" / "model_cache"
    settings = settings.model_copy(update={"fastembed_cache_path": str(project_cache)})

    hybrid = HybridRetriever(settings, db, repo, enable_semantic=True)
    res = hybrid.search(
        "How much electrical energy was bought from the utility grid?",
        expected_metric="Electricity consumption",
        limit=3,
    )
    assert res.semantic_active is True
    assert res.retrieval_mode == "hybrid (FTS5 + FastEmbed)"
    assert len(res.candidates) >= 1
    assert res.candidates[0].row["metric_name"] == "Electricity consumption"
    assert res.candidates[0].semantic_score > 0.3


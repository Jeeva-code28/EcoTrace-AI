"""Hybrid RAG search combining SQLite FTS5 BM25 + FastEmbed semantic search + reranking."""

from __future__ import annotations

from dataclasses import dataclass

from core.config import Settings
from database import DatabaseManager, EcoTraceRepository
from retrieval.embeddings import EmbeddingService
from retrieval.keyword_search import KeywordRetriever, RetrievalCandidate, RetrievalFilters
from retrieval.reranking import rerank_and_deduplicate
from retrieval.semantic_search import SemanticRetriever


@dataclass
class HybridSearchResult:
    """Returned ranked evidence list plus active retrieval mode diagnostics."""

    candidates: list[RetrievalCandidate]
    retrieval_mode: str
    semantic_active: bool


class HybridRetriever:
    """Executes keyword + semantic retrieval with deduplication and fallback."""

    def __init__(
        self,
        settings: Settings,
        db: DatabaseManager,
        repo: EcoTraceRepository,
        *,
        enable_semantic: bool = True,
    ) -> None:
        self.settings = settings
        self.keyword = KeywordRetriever(db)
        self.embeddings = EmbeddingService(settings)
        self.semantic = SemanticRetriever(repo, self.embeddings)
        self.enable_semantic = enable_semantic

    def search(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
        expected_metric: str | None = None,
        limit: int = 5,
    ) -> HybridSearchResult:
        kw_hits = self.keyword.search(query, filters=filters, limit=max(15, limit * 4))
        merged: dict[str, RetrievalCandidate] = {c.evidence_id: c for c in kw_hits}

        semantic_used = False
        if self.enable_semantic:
            sem_hits = self.semantic.search(query, filters=filters, limit=max(15, limit * 4))
            if self.embeddings.is_available:
                semantic_used = True
            for sem in sem_hits:
                if sem.evidence_id in merged:
                    existing = merged[sem.evidence_id]
                    existing.semantic_score = sem.semantic_score
                    existing.matched_via = "hybrid (FTS5 + FastEmbed)"
                else:
                    merged[sem.evidence_id] = sem

        ranked = rerank_and_deduplicate(
            list(merged.values()),
            filters=filters,
            expected_metric=expected_metric,
            limit=limit,
        )
        mode = "hybrid (FTS5 + FastEmbed)" if semantic_used else "keyword (FTS5)"
        return HybridSearchResult(candidates=ranked, retrieval_mode=mode, semantic_active=semantic_used)

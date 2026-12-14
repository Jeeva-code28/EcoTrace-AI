"""Semantic similarity retrieval over NumPy vector index."""

from __future__ import annotations

import numpy as np

from database import EcoTraceRepository
from retrieval.embeddings import EmbeddingService
from retrieval.keyword_search import RetrievalCandidate, RetrievalFilters


def _matches_filters(row: dict[str, object], filters: RetrievalFilters | None) -> bool:
    if not filters:
        return True
    checks = (
        ("company", filters.company),
        ("facility", filters.facility),
        ("metric_category", filters.metric_category),
        ("metric_name", filters.metric_name),
        ("source_type", filters.source_type),
    )
    for key, target in checks:
        if target and target.strip() and target.strip().lower() != "all":
            actual = str(row.get(key) or "").strip().lower()
            if actual != target.strip().lower():
                return False
    row_periods = {
        str(row.get("reporting_period") or "").strip().lower(),
        str(row.get("reporting_year") or "").strip().lower(),
    }
    for period_target in (filters.reporting_year, filters.reporting_period):
        if period_target and period_target.strip() and period_target.strip().lower() != "all":
            if period_target.strip().lower() not in row_periods:
                return False
    return True


class SemanticRetriever:
    """Performs cosine-similarity vector retrieval using FastEmbed + NumPy."""

    def __init__(self, repo: EcoTraceRepository, embeddings: EmbeddingService) -> None:
        self.repo = repo
        self.embeddings = embeddings

    def search(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
        limit: int = 20,
        min_score: float = 0.25,
    ) -> list[RetrievalCandidate]:
        if not query.strip():
            return []
        all_rows = self.repo.list_evidence(limit=10000)
        if not all_rows:
            return []

        # Incrementally ensure embeddings exist if model is available
        self.embeddings.sync_evidence_vectors(all_rows)
        ids, vecs = self.embeddings.load_index()
        if not ids or vecs.size == 0:
            return []

        q_vec = self.embeddings.embed_texts([query])
        if q_vec is None or len(q_vec) == 0:
            return []

        sims = (vecs @ q_vec[0]).astype(float)
        row_lookup = {str(r["evidence_id"]): r for r in all_rows}

        ranked_idx = np.argsort(-sims)
        results: list[RetrievalCandidate] = []
        for idx in ranked_idx:
            score = float(sims[int(idx)])
            if score < min_score:
                break
            ev_id = ids[int(idx)]
            row = row_lookup.get(ev_id)
            if not row or not _matches_filters(row, filters):
                continue
            results.append(
                RetrievalCandidate(
                    evidence_id=ev_id,
                    row=row,
                    keyword_score=0.0,
                    semantic_score=round(min(1.0, max(0.0, score)), 4),
                    final_score=round(min(1.0, max(0.0, score)), 4),
                    matched_via="semantic (FastEmbed)",
                )
            )
            if len(results) >= limit:
                break
        return results

"""SQLite FTS5 / BM25 keyword retrieval over extracted ESG evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from database import DatabaseManager

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "disclose", "does", "during",
        "for", "from", "has", "have", "how", "in", "is", "it", "its", "of", "on", "or",
        "organisation", "organization", "period", "report", "reported", "reporting",
        "the", "their", "this", "to", "was", "were", "what", "which", "with", "year",
    }
)


@dataclass(frozen=True)
class RetrievalFilters:
    """Metadata filters applied during evidence retrieval."""

    company: str | None = None
    reporting_year: str | None = None
    reporting_period: str | None = None
    facility: str | None = None
    metric_category: str | None = None
    metric_name: str | None = None
    source_type: str | None = None


@dataclass
class RetrievalCandidate:
    """Single retrieved evidence item with component scores."""

    evidence_id: str
    row: dict[str, Any]
    keyword_score: float = 0.0
    semantic_score: float = 0.0
    final_score: float = 0.0
    matched_via: str = "keyword"


def build_fts_query(text: str) -> str:
    """Convert natural language question into a safe FTS5 OR query."""
    tokens = re.findall(r"[A-Za-z0-9]+", (text or "").lower())
    keywords = [t for t in tokens if len(t) >= 2 and t not in _STOPWORDS]
    if not keywords:
        keywords = [t for t in tokens if len(t) >= 2]
    # Deduplicate preserving order and bound clause count for fast FTS5 evaluation
    seen: set[str] = set()
    unique: list[str] = []
    for tok in keywords:
        if tok not in seen:
            seen.add(tok)
            unique.append(f'"{tok}"')
        if len(unique) >= 14:
            break
    return " OR ".join(unique)


def _apply_sql_filters(filters: RetrievalFilters | None) -> tuple[str, list[Any]]:
    if not filters:
        return "", []
    clauses: list[str] = []
    params: list[Any] = []
    mapping = (
        ("e.company", filters.company),
        ("e.facility", filters.facility),
        ("e.metric_category", filters.metric_category),
        ("e.metric_name", filters.metric_name),
        ("e.source_type", filters.source_type),
    )
    for col, val in mapping:
        if val and val.strip() and val.strip().lower() != "all":
            clauses.append(f"LOWER(COALESCE({col}, '')) = LOWER(?)")
            params.append(val.strip())
    for period_val in (filters.reporting_year, filters.reporting_period):
        if period_val and period_val.strip() and period_val.strip().lower() != "all":
            cleaned = period_val.strip()
            clauses.append("(LOWER(COALESCE(e.reporting_period, '')) = LOWER(?) OR LOWER(COALESCE(e.reporting_year, '')) = LOWER(?))")
            params.extend([cleaned, cleaned])
    if not clauses:
        return "", []
    return " AND " + " AND ".join(clauses), params


class KeywordRetriever:
    """Performs BM25 keyword search using SQLite FTS5."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def search(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
        limit: int = 20,
    ) -> list[RetrievalCandidate]:
        fts_query = build_fts_query(query)
        if not fts_query:
            return []

        filter_sql, filter_params = _apply_sql_filters(filters)
        sql = f"""
            SELECT e.*, bm25(evidence_fts) AS bm25_rank
            FROM evidence_fts
            JOIN evidence e ON e.rowid = evidence_fts.rowid
            WHERE evidence_fts MATCH ? AND e.is_duplicate = 0 {filter_sql}
            ORDER BY bm25_rank ASC
            LIMIT ?;
        """
        params: list[Any] = [fts_query, *filter_params, limit]

        with self.db.transaction() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

        if not rows:
            return []

        raw_scores = [abs(float(r["bm25_rank"])) for r in rows]
        query_terms = [t.strip('"') for t in fts_query.split(" OR ") if t.strip('"')]
        total_terms = max(1, len(query_terms))

        candidates: list[RetrievalCandidate] = []
        for row, raw in zip(rows, raw_scores):
            row_dict = dict(row)
            row_dict.pop("bm25_rank", None)
            haystack = " ".join(
                [
                    str(row_dict.get("metric_name") or ""),
                    str(row_dict.get("source_text") or ""),
                ]
            ).lower()
            matched_terms = sum(1 for qt in query_terms if qt in haystack)
            coverage = matched_terms / total_terms
            bm25_strength = raw / (raw + 4.0)
            # Combine term coverage and BM25 saturation without inflating weak 1-hit matches
            norm_score = min(1.0, (0.65 * coverage) + (0.35 * bm25_strength))
            candidates.append(
                RetrievalCandidate(
                    evidence_id=row_dict["evidence_id"],
                    row=row_dict,
                    keyword_score=round(norm_score, 4),
                    semantic_score=0.0,
                    final_score=round(norm_score, 4),
                    matched_via="keyword (FTS5)",
                )
            )
        candidates.sort(key=lambda c: c.keyword_score, reverse=True)
        return candidates

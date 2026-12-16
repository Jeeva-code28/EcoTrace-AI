"""Evidence reranking and duplicate suppression for Hybrid RAG."""

from __future__ import annotations

from retrieval.keyword_search import RetrievalCandidate, RetrievalFilters


def rerank_and_deduplicate(
    candidates: list[RetrievalCandidate],
    *,
    filters: RetrievalFilters | None = None,
    expected_metric: str | None = None,
    limit: int = 5,
) -> list[RetrievalCandidate]:
    """Combine retrieval signals, primary-source boosts, metadata matches, and remove duplicates."""
    deduped: list[RetrievalCandidate] = []
    seen_hashes: set[str] = set()
    seen_prefixes: set[str] = set()

    for cand in candidates:
        row = cand.row
        # Suppress duplicate evidence records so repeated copies don't inflate confidence
        c_hash = str(row.get("content_hash") or "")
        if row.get("is_duplicate"):
            continue
        if c_hash and c_hash in seen_hashes:
            continue

        norm_prefix = " ".join(str(row.get("source_text") or "").lower().split())[:160]
        if norm_prefix and norm_prefix in seen_prefixes:
            continue

        if c_hash:
            seen_hashes.add(c_hash)
        if norm_prefix:
            seen_prefixes.add(norm_prefix)

        base_score = 0.55 * cand.semantic_score + 0.45 * cand.keyword_score
        if cand.semantic_score == 0.0:
            base_score = cand.keyword_score * 0.85
        elif cand.keyword_score == 0.0:
            base_score = cand.semantic_score * 0.90

        boost = 0.0
        source_type = str(row.get("source_type") or "primary").lower()
        if source_type == "primary":
            boost += 0.05
        elif source_type == "secondary":
            boost -= 0.05

        if expected_metric and row.get("metric_name"):
            exp_l = expected_metric.lower()
            row_m_l = str(row["metric_name"]).lower()
            if exp_l in row_m_l or row_m_l in exp_l:
                boost += 0.12
            else:
                exp_stems = {w[:5] for w in exp_l.split() if len(w) >= 5}
                row_stems = {w[:5] for w in row_m_l.split() if len(w) >= 5}
                if exp_stems & row_stems:
                    boost += 0.08

        if row.get("value_numeric") is not None:
            boost += 0.06

        if filters:
            if filters.company and str(row.get("company") or "").lower() == filters.company.lower():
                boost += 0.04
            row_periods = {
                str(row.get("reporting_year") or "").lower(),
                str(row.get("reporting_period") or "").lower(),
            }
            if (
                (filters.reporting_year and filters.reporting_year.lower() in row_periods)
                or (filters.reporting_period and filters.reporting_period.lower() in row_periods)
            ):
                boost += 0.04
            if filters.facility and str(row.get("facility") or "").lower() == filters.facility.lower():
                boost += 0.04

        final = round(min(1.0, max(0.0, base_score + boost)), 4)
        cand.final_score = final
        deduped.append(cand)

    deduped.sort(key=lambda c: c.final_score, reverse=True)
    return deduped[:limit]

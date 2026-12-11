"""Semantic ESG question mapper combining terminology/unit rules and optional embeddings."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from retrieval.embeddings import EmbeddingService


@dataclass(frozen=True)
class CanonicalESGMetric:
    name: str
    category: str
    framework_indicator: str
    synonyms: tuple[str, ...]
    compatible_units: tuple[str, ...]
    incompatible_units: tuple[str, ...]
    exclusion_terms: tuple[str, ...] = ()


CANONICAL_METRICS: tuple[CanonicalESGMetric, ...] = (
    CanonicalESGMetric(
        name="Scope 1 GHG emissions",
        category="Environmental",
        framework_indicator="BRSR P6-E7 / GRI 305-1",
        synonyms=("scope 1", "direct greenhouse gas", "direct ghg", "stationary combustion", "mobile combustion", "refrigerant"),
        compatible_units=("tco2e", "mtco2e", "kgco2e", "tonnes"),
        incompatible_units=("kl", "m3", "mwh", "kwh", "hours", "%"),
        exclusion_terms=("scope 2", "scope 3"),
    ),
    CanonicalESGMetric(
        name="Scope 2 GHG emissions",
        category="Environmental",
        framework_indicator="BRSR P6-E7 / GRI 305-2",
        synonyms=("scope 2", "indirect greenhouse gas", "indirect ghg", "location-based", "market-based", "purchased electricity emissions"),
        compatible_units=("tco2e", "mtco2e", "kgco2e", "tonnes"),
        incompatible_units=("kl", "m3", "hours"),
        exclusion_terms=("scope 1", "scope 3"),
    ),
    CanonicalESGMetric(
        name="Scope 3 GHG emissions",
        category="Environmental",
        framework_indicator="BRSR P6-L2 / GRI 305-3",
        synonyms=("scope 3", "value chain emissions", "upstream emissions", "downstream emissions", "business travel emissions"),
        compatible_units=("tco2e", "mtco2e", "kgco2e"),
        incompatible_units=("kl", "m3", "hours"),
        exclusion_terms=("scope 1", "scope 2"),
    ),
    CanonicalESGMetric(
        name="Electricity consumption",
        category="Environmental",
        framework_indicator="BRSR P6-E1 / GRI 302-1",
        synonyms=(
            "electricity consumption",
            "purchased electricity",
            "purchased electrical energy",
            "electrical energy",
            "electricity usage",
            "grid electricity",
            "power consumed",
        ),
        compatible_units=("mwh", "kwh", "gwh", "gj", "tj", "mj"),
        incompatible_units=("kl", "m3", "tco2e", "hours"),
    ),
    CanonicalESGMetric(
        name="Renewable energy",
        category="Environmental",
        framework_indicator="BRSR P6-E1 / GRI 302-1",
        synonyms=("renewable energy", "renewable electricity", "solar power", "wind energy", "clean electricity", "renewable share"),
        compatible_units=("mwh", "kwh", "gj", "%"),
        incompatible_units=("kl", "m3"),
    ),
    CanonicalESGMetric(
        name="Total energy consumption",
        category="Environmental",
        framework_indicator="BRSR P6-E1 / GRI 302-1",
        synonyms=("total energy", "energy consumption", "fuel consumption", "energy intensity"),
        compatible_units=("gj", "tj", "mj", "mwh", "kwh", "tco2e/revenue"),
        incompatible_units=("kl", "m3"),
    ),
    CanonicalESGMetric(
        name="Water withdrawal",
        category="Environmental",
        framework_indicator="BRSR P6-E3 / GRI 303-3",
        synonyms=("water withdrawal", "water withdrawn", "freshwater withdrawal", "surface water", "groundwater", "municipal water"),
        compatible_units=("kl", "m3", "ml", "litres", "liters"),
        incompatible_units=("mwh", "kwh", "tco2e"),
        exclusion_terms=("water consumption", "water discharge", "wastewater discharged"),
    ),
    CanonicalESGMetric(
        name="Water consumption",
        category="Environmental",
        framework_indicator="BRSR P6-E3 / GRI 303-5",
        synonyms=("water consumption", "total water consumed", "net water consumption"),
        compatible_units=("kl", "m3", "ml", "litres", "liters"),
        incompatible_units=("mwh", "kwh", "tco2e"),
        exclusion_terms=("water withdrawal", "water discharge", "wastewater discharged"),
    ),
    CanonicalESGMetric(
        name="Water discharge",
        category="Environmental",
        framework_indicator="BRSR P6-E4 / GRI 303-4",
        synonyms=("water discharge", "water discharged", "effluent discharge", "wastewater discharged"),
        compatible_units=("kl", "m3", "ml", "litres", "liters"),
        incompatible_units=("mwh", "kwh", "tco2e"),
        exclusion_terms=("water withdrawal", "water consumption"),
    ),
    CanonicalESGMetric(
        name="Wastewater recycled",
        category="Environmental",
        framework_indicator="BRSR P6-E4 / GRI 303-3",
        synonyms=("wastewater recycled", "water recycled", "water reused", "zero liquid discharge", "zld"),
        compatible_units=("kl", "m3", "%", "litres"),
        incompatible_units=("mwh", "kwh", "tco2e"),
    ),
    CanonicalESGMetric(
        name="Waste generated",
        category="Environmental",
        framework_indicator="BRSR P6-E9 / GRI 306-3",
        synonyms=("waste generated", "hazardous waste", "non-hazardous waste", "e-waste", "plastic waste", "waste recycled", "landfill"),
        compatible_units=("mt", "tonnes", "kg", "%"),
        incompatible_units=("mwh", "kwh", "kl"),
    ),
    CanonicalESGMetric(
        name="Workforce diversity",
        category="Social",
        framework_indicator="BRSR P3-E1 / GRI 405-1",
        synonyms=("workforce", "employees", "women", "female", "gender diversity", "differently abled", "attrition", "turnover"),
        compatible_units=("count", "fte", "%", "employees"),
        incompatible_units=("tco2e", "mwh", "kl"),
    ),
    CanonicalESGMetric(
        name="Occupational health & safety",
        category="Social",
        framework_indicator="BRSR P3-E11 / GRI 403-9",
        synonyms=("ltifr", "lost time injury", "workplace safety", "fatalities", "recordable injury", "health and safety"),
        compatible_units=("rate", "count", "hours", "%"),
        incompatible_units=("tco2e", "mwh", "kl"),
    ),
    CanonicalESGMetric(
        name="Training & development",
        category="Social",
        framework_indicator="BRSR P3-E8 / GRI 404-1",
        synonyms=("training hours", "skill upgradation", "employee training", "learning hours"),
        compatible_units=("hours", "hours/employee", "%"),
        incompatible_units=("tco2e", "kl"),
    ),
    CanonicalESGMetric(
        name="Board governance & oversight",
        category="Governance",
        framework_indicator="BRSR Section A / GRI 2-9",
        synonyms=("board of directors", "independent directors", "ethics", "whistleblower", "anti-bribery", "anti-corruption", "risk management", "cybersecurity", "audit committee"),
        compatible_units=("%", "count", "yes/no", "narrative"),
        incompatible_units=("tco2e", "mwh", "kl"),
    ),
)


@dataclass
class SemanticMappingResult:
    mapped_metric: str | None
    mapped_category: str | None
    framework_indicator: str | None
    confidence: float
    method: str
    ambiguous: bool = False


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


class SemanticQuestionMapper:
    """Maps diverse ESG question phrasings to canonical ESG metrics with unit & scope guardrails."""

    def __init__(self, embeddings: EmbeddingService | None = None) -> None:
        self.embeddings = embeddings
        self._metric_vecs: np.ndarray | None = None

    def _ensure_metric_vectors(self) -> np.ndarray | None:
        if self._metric_vecs is not None:
            return self._metric_vecs
        if not self.embeddings or not self.embeddings.is_available:
            return None
        descriptions = [
            f"{m.name} ({m.category}): {', '.join(m.synonyms)}" for m in CANONICAL_METRICS
        ]
        vecs = self.embeddings.embed_texts(descriptions)
        self._metric_vecs = vecs
        return vecs

    def map_question(
        self,
        question_text: str,
        *,
        hint_metric_name: str | None = None,
        expected_unit: str | None = None,
        use_embeddings: bool = True,
    ) -> SemanticMappingResult:
        combined = f"{hint_metric_name or ''} {question_text}".strip()
        if not combined:
            return SemanticMappingResult(None, None, None, 0.0, "empty_question", ambiguous=False)

        q_lower = combined.lower()
        q_tokens = _tokenize(combined)
        unit_lower = (expected_unit or "").strip().lower()

        sem_sims: np.ndarray | None = None
        if use_embeddings:
            m_vecs = self._ensure_metric_vectors()
            if m_vecs is not None and self.embeddings is not None:
                q_vec = self.embeddings.embed_texts([combined])
                if q_vec is not None and len(q_vec) > 0:
                    sem_sims = (m_vecs @ q_vec[0]).astype(float)

        scored: list[tuple[float, CanonicalESGMetric]] = []
        used_sem = False

        for idx, metric in enumerate(CANONICAL_METRICS):
            if unit_lower and any(u == unit_lower for u in metric.incompatible_units):
                continue
            if any(ex in q_lower for ex in metric.exclusion_terms) and not any(
                syn in q_lower for syn in metric.synonyms
            ):
                continue

            phrase_hits = sum(1 for syn in metric.synonyms if syn in q_lower)
            syn_tokens = set().union(*(_tokenize(s) for s in metric.synonyms)) | _tokenize(metric.name)
            overlap = len(q_tokens & syn_tokens) / max(1, min(len(q_tokens), len(syn_tokens)))
            rule_score = min(1.0, (0.45 * min(phrase_hits, 2)) + (0.35 * overlap))

            if unit_lower and any(u == unit_lower for u in metric.compatible_units):
                rule_score = min(1.0, rule_score + 0.12)

            if sem_sims is not None:
                sem_score = float(max(0.0, sem_sims[idx]))
                score = 0.65 * rule_score + 0.35 * sem_score
                used_sem = True
            else:
                score = rule_score

            scored.append((score, metric))

        if not scored:
            return SemanticMappingResult(
                mapped_metric=hint_metric_name.strip() if hint_metric_name else None,
                mapped_category=None,
                framework_indicator=None,
                confidence=0.0,
                method="unmapped",
                ambiguous=True,
            )

        scored.sort(key=lambda pair: pair[0], reverse=True)
        best_score, best_metric = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        is_ambiguous = best_score >= 0.32 and (best_score - second_score) < 0.03

        if best_score < 0.32:
            return SemanticMappingResult(
                mapped_metric=hint_metric_name.strip() if hint_metric_name else None,
                mapped_category=None,
                framework_indicator=None,
                confidence=round(best_score, 4),
                method="unmapped",
                ambiguous=True,
            )

        return SemanticMappingResult(
            mapped_metric=best_metric.name,
            mapped_category=best_metric.category,
            framework_indicator=best_metric.framework_indicator,
            confidence=round(min(1.0, best_score), 4),
            method="rules+fastembed" if used_sem else "rules+keyword",
            ambiguous=is_ambiguous,
        )

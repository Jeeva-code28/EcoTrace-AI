"""Agent 7: ESG Mapping Agent — maps questionnaire questions to canonical ESG metrics & indicators."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import AgentContext, BaseAgent
from retrieval import EmbeddingService, SemanticQuestionMapper


class ESGMappingInput(BaseModel):
    questionnaire_id: str | None = None
    questions_inline: list[dict[str, str]] = Field(default_factory=list)


class ESGMappingItem(BaseModel):
    question_id: str
    mapped_metric: str | None
    mapped_category: str | None
    framework_indicator: str | None
    confidence: float
    method: str
    ambiguous: bool = False
    explanation: str = ""


class ESGMappingOutput(BaseModel):
    mapped_count: int
    unmapped_count: int = 0
    ambiguous_count: int = 0
    total_questions: int
    mapping_method: str = "rules+keyword"
    mappings: list[ESGMappingItem] = Field(default_factory=list)
    skipped: bool = False
    summary: str


class ESGMappingAgent(BaseAgent):
    agent_id = "esg_mapping"
    name = "ESG Mapping Agent"
    description = "Maps questionnaire items to canonical ESG metrics and BRSR/GRI indicators."
    dependencies = ("document_extraction",)
    input_schema = ESGMappingInput
    output_schema = ESGMappingOutput

    def run(self, payload: ESGMappingInput, ctx: AgentContext) -> tuple[ESGMappingOutput, list[str], int | None]:
        qid = payload.questionnaire_id or ctx.questionnaire_id
        if not qid and not payload.questions_inline:
            return (
                ESGMappingOutput(
                    mapped_count=0,
                    total_questions=0,
                    skipped=True,
                    summary="No questionnaire or inline questions selected.",
                ),
                ["Skipped ESG mapping (no questionnaire_id or inline questions)."],
                None,
            )

        emb = EmbeddingService(ctx.settings) if ctx.enable_semantic else None
        mapper = SemanticQuestionMapper(emb)
        use_emb = bool(ctx.enable_semantic and emb is not None and emb.is_available)

        mapped = 0
        unmapped = 0
        ambiguous = 0
        items: list[ESGMappingItem] = []

        if payload.questions_inline:
            for idx, raw_q in enumerate(payload.questions_inline, start=1):
                q_text = (raw_q.get("question_text") or "").strip()
                res = mapper.map_question(
                    q_text,
                    hint_metric_name=raw_q.get("metric_name"),
                    expected_unit=raw_q.get("expected_unit"),
                    use_embeddings=use_emb,
                )
                if res.mapped_metric:
                    mapped += 1
                else:
                    unmapped += 1
                if res.ambiguous:
                    ambiguous += 1
                items.append(
                    ESGMappingItem(
                        question_id=raw_q.get("question_id") or f"INLINE-{idx}",
                        mapped_metric=res.mapped_metric,
                        mapped_category=res.mapped_category,
                        framework_indicator=res.framework_indicator,
                        confidence=res.confidence,
                        method=res.method,
                        ambiguous=res.ambiguous,
                    )
                )
            total = len(payload.questions_inline)
        else:
            questions = ctx.repo.list_questions(qid)  # type: ignore[arg-type]
            total = len(questions)
            with ctx.db.transaction() as conn:
                for q in questions:
                    res = mapper.map_question(
                        q["question_text"],
                        hint_metric_name=q.get("metric_name"),
                        expected_unit=q.get("expected_unit"),
                        use_embeddings=use_emb,
                    )
                    if res.mapped_metric:
                        mapped += 1
                    else:
                        unmapped += 1
                    if res.ambiguous:
                        ambiguous += 1
                    conn.execute(
                        """
                        UPDATE questions
                        SET mapped_metric = COALESCE(?, mapped_metric),
                            framework_indicator = COALESCE(?, framework_indicator),
                            updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                        WHERE id = ?;
                        """,
                        (res.mapped_metric, res.framework_indicator, q["id"]),
                    )
                    if len(items) < 50:
                        items.append(
                            ESGMappingItem(
                                question_id=q["question_id"],
                                mapped_metric=res.mapped_metric,
                                mapped_category=res.mapped_category,
                                framework_indicator=res.framework_indicator,
                                confidence=res.confidence,
                                method=res.method,
                                ambiguous=res.ambiguous,
                                explanation=res.explanation,
                            )
                        )

        method_label = "rules+fastembed" if use_emb else "rules+keyword"
        summary = f"Mapped {mapped}/{total} questions via {method_label} ({unmapped} unmapped, {ambiguous} ambiguous)."
        return (
            ESGMappingOutput(
                mapped_count=mapped,
                unmapped_count=unmapped,
                ambiguous_count=ambiguous,
                total_questions=total,
                mapping_method=method_label,
                mappings=items,
                summary=summary,
            ),
            [summary],
            None,
        )

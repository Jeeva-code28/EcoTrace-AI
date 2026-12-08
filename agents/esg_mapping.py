"""Agent 7: ESG Mapping Agent — maps questionnaire questions to canonical ESG metrics & indicators."""

from __future__ import annotations

from pydantic import BaseModel

from agents.base import AgentContext, BaseAgent
from retrieval import EmbeddingService, SemanticQuestionMapper


class ESGMappingInput(BaseModel):
    questionnaire_id: str | None = None


class ESGMappingOutput(BaseModel):
    mapped_count: int
    total_questions: int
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
        if not qid:
            return (
                ESGMappingOutput(mapped_count=0, total_questions=0, skipped=True, summary="No questionnaire selected."),
                ["Skipped ESG mapping (no questionnaire_id)."],
                None,
            )

        questions = ctx.repo.list_questions(qid)
        emb = EmbeddingService(ctx.settings) if ctx.enable_semantic else None
        mapper = SemanticQuestionMapper(emb)

        mapped = 0
        with ctx.db.transaction() as conn:
            for q in questions:
                res = mapper.map_question(
                    q["question_text"],
                    hint_metric_name=q.get("metric_name"),
                    expected_unit=q.get("expected_unit"),
                    use_embeddings=False,
                )
                if res.mapped_metric:
                    mapped += 1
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

        return (
            ESGMappingOutput(
                mapped_count=mapped,
                total_questions=len(questions),
                summary=f"Mapped {mapped}/{len(questions)} questions to canonical ESG metrics.",
            ),
            [f"Mapped {mapped} of {len(questions)} questions in questionnaire {qid}."],
            None,
        )

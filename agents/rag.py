"""Agent 8: RAG Agent — retrieves, ranks, filters, deduplicates, and answers questionnaire items."""

from __future__ import annotations

from pydantic import BaseModel

from agents.base import AgentContext, BaseAgent
from retrieval import RetrievalFilters
from services.questionnaire_service import QuestionnaireService


class RAGInput(BaseModel):
    questionnaire_id: str | None = None
    batch_size: int = 35
    max_questions: int | None = None


class RAGOutput(BaseModel):
    processed_count: int
    answered_count: int
    insufficient_count: int
    retrieval_mode: str = "keyword (FTS5)"
    skipped: bool = False
    summary: str


class RAGAgent(BaseAgent):
    agent_id = "rag"
    name = "RAG Agent"
    description = "Executes Hybrid RAG retrieval, deduplication, and grounded answer generation."
    dependencies = ("esg_mapping",)
    input_schema = RAGInput
    output_schema = RAGOutput

    def run(self, payload: RAGInput, ctx: AgentContext) -> tuple[RAGOutput, list[str], int | None]:
        qid = payload.questionnaire_id or ctx.questionnaire_id
        if not qid:
            return (
                RAGOutput(
                    processed_count=0,
                    answered_count=0,
                    insufficient_count=0,
                    skipped=True,
                    summary="No questionnaire selected for RAG.",
                ),
                ["Skipped RAG (no questionnaire_id)."],
                None,
            )

        q_svc = QuestionnaireService(ctx.settings, ctx.db, ctx.repo, enable_semantic=ctx.enable_semantic)
        filters = RetrievalFilters(company=ctx.company, reporting_year=ctx.reporting_year)
        res = q_svc.process_questionnaire(
            qid,
            workflow_run_id=ctx.workflow_run_id,
            filters=filters,
            batch_size=payload.batch_size,
            max_questions=payload.max_questions,
            use_llm=ctx.use_llm,
        )
        out = RAGOutput(
            processed_count=res.processed_count,
            answered_count=res.verified_or_review_count,
            insufficient_count=res.insufficient_count,
            retrieval_mode=res.retrieval_mode,
            summary=(
                f"Processed {res.processed_count} questions via {res.retrieval_mode}: "
                f"{res.verified_or_review_count} grounded, {res.insufficient_count} insufficient."
            ),
        )
        logs = [out.summary]
        return out, logs, res.total_tokens_used or None

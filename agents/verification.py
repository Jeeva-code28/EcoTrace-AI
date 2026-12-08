"""Agent 11: Verification Agent — checks citations, periods, units, boundaries, and conflicts."""

from __future__ import annotations

from pydantic import BaseModel

from agents.base import AgentContext, BaseAgent
from verification import VerificationService


class VerificationInput(BaseModel):
    questionnaire_id: str | None = None


class VerificationOutput(BaseModel):
    checked_answers: int
    citations_passed: int
    citations_failed: int
    conflicts_detected: int
    summary: str


class VerificationAgent(BaseAgent):
    agent_id = "verification"
    name = "Verification Agent"
    description = "Validates answer citations, calculations, units, boundaries, and conflicting evidence."
    dependencies = ("calculation", "compliance")
    input_schema = VerificationInput
    output_schema = VerificationOutput

    def run(self, payload: VerificationInput, ctx: AgentContext) -> tuple[VerificationOutput, list[str], int | None]:
        ver = VerificationService(ctx.db, ctx.repo)
        qid = payload.questionnaire_id or ctx.questionnaire_id
        if qid:
            stats = ver.verify_questionnaire_answers(qid, workflow_run_id=ctx.workflow_run_id)
        else:
            conflicts = ver.conflict_detector.detect_conflicts(workflow_run_id=ctx.workflow_run_id)
            stats = {
                "checked_answers": 0,
                "citations_passed": 0,
                "citations_failed": 0,
                "conflicts_detected": len(conflicts),
            }

        summary = (
            f"Verified {stats['checked_answers']} answer(s) "
            f"({stats['citations_passed']} citation pass, {stats['citations_failed']} fail); "
            f"detected {stats['conflicts_detected']} new conflict(s)."
        )
        return VerificationOutput(**stats, summary=summary), [summary], None

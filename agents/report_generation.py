"""Agent 12: Report Generation Agent — produces auditable Markdown, HTML, CSV, and Excel reports."""

from __future__ import annotations

from pydantic import BaseModel

from agents.base import AgentContext, BaseAgent


class ReportGenerationInput(BaseModel):
    questionnaire_id: str | None = None


class ReportGenerationOutput(BaseModel):
    report_id: str
    markdown_path: str
    html_path: str
    csv_path: str | None = None
    xlsx_path: str | None = None
    summary: str


class ReportGenerationAgent(BaseAgent):
    agent_id = "report_generation"
    name = "Report Generation Agent"
    description = "Generates verifiable ESG audit reports and downloadable questionnaire exports."
    dependencies = ("verification",)
    input_schema = ReportGenerationInput
    output_schema = ReportGenerationOutput

    def run(
        self, payload: ReportGenerationInput, ctx: AgentContext
    ) -> tuple[ReportGenerationOutput, list[str], int | None]:
        from services.report_service import ReportService

        rep_svc = ReportService(ctx.settings, ctx.db, ctx.repo)
        files = rep_svc.generate_esg_report(
            company=ctx.company,
            reporting_period=ctx.reporting_period or ctx.reporting_year,
            questionnaire_id=payload.questionnaire_id or ctx.questionnaire_id,
            workflow_run_id=ctx.workflow_run_id,
        )
        return (
            ReportGenerationOutput(
                report_id=files.report_id,
                markdown_path=str(files.markdown_path),
                html_path=str(files.html_path),
                csv_path=str(files.csv_path) if files.csv_path else None,
                xlsx_path=str(files.xlsx_path) if files.xlsx_path else None,
                summary=files.summary,
            ),
            [files.summary],
            None,
        )

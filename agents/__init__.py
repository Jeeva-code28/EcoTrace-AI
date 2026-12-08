"""EcoTrace AI 12-Agent Package and Default Registry Builder."""

from agents.base import AgentContext, AgentResult, AgentStatus, BaseAgent
from agents.calculation import CalculationAgent
from agents.compliance import ComplianceAgent
from agents.document_extraction import DocumentExtractionAgent
from agents.esg_mapping import ESGMappingAgent
from agents.orchestrator import OrchestratorAgent, OrchestratorInput, OrchestratorOutput
from agents.planner import PlannerAgent
from agents.rag import RAGAgent
from agents.registry import AgentRegistry
from agents.report_generation import ReportGenerationAgent
from agents.research import ResearchAgent
from agents.verification import VerificationAgent
from agents.web_scraping import WebScrapingAgent
from agents.web_search import WebSearchAgent


def build_default_registry() -> AgentRegistry:
    """Register all 12 genuine EcoTrace AI agents with explicit dependency order."""
    registry = AgentRegistry()
    orchestrator = OrchestratorAgent(registry)
    for agent in (
        orchestrator,
        PlannerAgent(),
        ResearchAgent(),
        WebSearchAgent(),
        WebScrapingAgent(),
        DocumentExtractionAgent(),
        ESGMappingAgent(),
        RAGAgent(),
        CalculationAgent(),
        ComplianceAgent(),
        VerificationAgent(),
        ReportGenerationAgent(),
    ):
        registry.register(agent)
    return registry


__all__ = [
    "AgentContext",
    "AgentRegistry",
    "AgentResult",
    "AgentStatus",
    "BaseAgent",
    "CalculationAgent",
    "ComplianceAgent",
    "DocumentExtractionAgent",
    "ESGMappingAgent",
    "OrchestratorAgent",
    "OrchestratorInput",
    "OrchestratorOutput",
    "PlannerAgent",
    "RAGAgent",
    "ReportGenerationAgent",
    "ResearchAgent",
    "VerificationAgent",
    "WebScrapingAgent",
    "WebSearchAgent",
    "build_default_registry",
]

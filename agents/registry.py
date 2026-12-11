"""Dynamic agent registry managing all 12 EcoTrace AI agents and SQLite persistence."""

from __future__ import annotations

from core.exceptions import AgentExecutionError
from database import EcoTraceRepository
from database.models import AgentRegistryRecord
from agents.base import BaseAgent


class AgentRegistry:
    """Registers, validates, and resolves the 12 EcoTrace AI agents."""

    def __init__(self) -> None:
        self._agents: dict[str, BaseAgent] = {}

    def register(self, agent: BaseAgent) -> None:
        if not agent.agent_id:
            raise AgentExecutionError("Agent must define a non-empty agent_id.")
        if agent.agent_id in self._agents:
            raise AgentExecutionError(f"Duplicate agent_id registration rejected: '{agent.agent_id}'.")
        self._agents[agent.agent_id] = agent

    def get(self, agent_id: str) -> BaseAgent:
        if agent_id not in self._agents:
            raise AgentExecutionError(f"Agent '{agent_id}' is not registered.")
        return self._agents[agent_id]

    def list_agents(self) -> list[BaseAgent]:
        return list(self._agents.values())

    def sync_to_db(self, repo: EcoTraceRepository) -> int:
        """Persist all registered agent definitions into SQLite agent_registry."""
        for agent in self._agents.values():
            repo.upsert_agent_registry(
                AgentRegistryRecord(
                    agent_id=agent.agent_id,
                    name=agent.name,
                    description=agent.description,
                    input_schema_name=agent.input_schema.__name__,
                    output_schema_name=agent.output_schema.__name__,
                    dependencies=list(agent.dependencies),
                    is_active=True,
                )
            )
        return len(self._agents)

    def execution_order(self) -> list[str]:
        """Return topological execution order of registered agents with cycle detection."""
        visited: set[str] = set()
        visiting: set[str] = set()
        order: list[str] = []

        def _visit(aid: str) -> None:
            if aid in visited:
                return
            if aid in visiting:
                raise AgentExecutionError(f"Circular agent dependency detected involving '{aid}'.")
            visiting.add(aid)
            agent = self.get(aid)
            for dep in agent.dependencies:
                if dep in self._agents:
                    _visit(dep)
            visiting.remove(aid)
            visited.add(aid)
            order.append(aid)

        for aid in self._agents:
            _visit(aid)
        return order

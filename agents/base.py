"""Base contracts, typed context, status enums, and execution tracking for EcoTrace AI agents."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from core.config import Settings
from core.exceptions import AgentExecutionError, TransientAgentError
from database import DatabaseManager, EcoTraceRepository, new_id


class AgentStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    RETRYING = "RETRYING"
    SKIPPED = "SKIPPED"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class AgentContext:
    """Typed shared execution context passed across agents in a workflow run."""

    workflow_run_id: str
    settings: Settings
    db: DatabaseManager
    repo: EcoTraceRepository
    company: str | None = None
    reporting_year: str | None = None
    reporting_period: str | None = None
    questionnaire_id: str | None = None
    document_paths: list[Path] = field(default_factory=list)
    web_queries: list[str] = field(default_factory=list)
    web_urls: list[str] = field(default_factory=list)
    enable_semantic: bool = True
    use_llm: bool = False
    fault_injection_agent: str | None = None
    fault_already_triggered: set[str] = field(default_factory=set)
    artifacts: dict[str, Any] = field(default_factory=dict)


class AgentResult(BaseModel):
    """Typed execution record emitted by every agent invocation."""

    execution_id: str = Field(default_factory=lambda: new_id("run"))
    agent_id: str
    agent_name: str
    status: AgentStatus
    started_at: str
    ended_at: str
    duration_ms: float
    logs: list[str] = Field(default_factory=list)
    error_message: str | None = None
    retry_count: int = 0
    input_summary: str = ""
    output_reference: str = ""
    token_usage: int | None = None
    estimated_cost_usd: float | None = None
    output_data: dict[str, Any] = Field(default_factory=dict)


class BaseAgent(ABC):
    """Abstract base class for all 12 genuine EcoTrace AI agents."""

    agent_id: str = ""
    name: str = ""
    description: str = ""
    dependencies: tuple[str, ...] = ()
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]

    @abstractmethod
    def run(self, payload: BaseModel, ctx: AgentContext) -> tuple[BaseModel, list[str], int | None]:
        """Execute genuine domain logic and return (validated_output, logs, token_usage)."""

    def execute(self, raw_input: dict[str, Any], ctx: AgentContext, *, retry_count: int = 0) -> AgentResult:
        started_at = utc_now_iso()
        t0 = time.perf_counter()
        logs: list[str] = []

        try:
            validated_in = self.input_schema.model_validate(raw_input)
            in_summary = validated_in.model_dump_json()[:300]

            # Development-only controlled fault injection (never active in production)
            if (
                ctx.settings.fault_injection_allowed
                and ctx.fault_injection_agent == self.agent_id
                and self.agent_id not in ctx.fault_already_triggered
            ):
                ctx.fault_already_triggered.add(self.agent_id)
                raise TransientAgentError(
                    f"[FAULT_INJECTION] Controlled transient failure triggered in '{self.agent_id}'."
                )

            out_model, run_logs, token_usage = self.run(validated_in, ctx)
            logs.extend(run_logs)
            validated_out = self.output_schema.model_validate(out_model.model_dump())

            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            out_dict = validated_out.model_dump()
            status = AgentStatus.SKIPPED if out_dict.get("skipped") else AgentStatus.COMPLETED
            return AgentResult(
                agent_id=self.agent_id,
                agent_name=self.name,
                status=status,
                started_at=started_at,
                ended_at=utc_now_iso(),
                duration_ms=elapsed,
                logs=logs,
                retry_count=retry_count,
                input_summary=in_summary,
                output_reference=str(out_dict.get("summary") or f"{self.agent_id}_output"),
                token_usage=token_usage,
                estimated_cost_usd=None,
                output_data=out_dict,
            )
        except TransientAgentError as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            logs.append(f"Transient failure: {exc}")
            return AgentResult(
                agent_id=self.agent_id,
                agent_name=self.name,
                status=AgentStatus.FAILED,
                started_at=started_at,
                ended_at=utc_now_iso(),
                duration_ms=elapsed,
                logs=logs,
                error_message=str(exc),
                retry_count=retry_count,
                input_summary=str(raw_input)[:300],
                output_reference="",
            )
        except Exception as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 2)
            err_msg = f"{type(exc).__name__}: {exc}"
            logs.append(f"Error: {err_msg}")
            return AgentResult(
                agent_id=self.agent_id,
                agent_name=self.name,
                status=AgentStatus.FAILED,
                started_at=started_at,
                ended_at=utc_now_iso(),
                duration_ms=elapsed,
                logs=logs,
                error_message=err_msg,
                retry_count=retry_count,
                input_summary=str(raw_input)[:300],
                output_reference="",
            )

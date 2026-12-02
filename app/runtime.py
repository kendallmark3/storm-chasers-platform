"""Per-execution runtime dependencies and the LangGraph state contract."""
from __future__ import annotations

import operator
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Annotated, Any, Optional, TypedDict

from app.contracts import (AnalysisResult, AssessmentRequest, CallerContext, RepoSnapshot, ResearchSummary,
                           StepRecord, ToolRecord, WorkflowPlan)
from app.models.router import ModelRouter
from app.settings import Settings
from app.tools.deterministic import CheckFinding
from app.tools.github_tools import RepoSession
from app.validation import ValidationReport


class GraphState(TypedDict, total=False):
    execution_id: str
    request: AssessmentRequest
    caller: CallerContext
    plan: Optional[WorkflowPlan]
    plan_source: str  # model | fallback
    snapshot: Optional[RepoSnapshot]
    research: Optional[ResearchSummary]
    research_done: bool
    checks_done: bool
    check_findings: list[CheckFinding]
    analysis: Optional[AnalysisResult]
    analysis_attempts: int
    feedback: str
    validation: Optional[ValidationReport]
    next: str
    route_log: Annotated[list[str], operator.add]
    steps: Annotated[list[StepRecord], operator.add]
    tools: Annotated[list[ToolRecord], operator.add]
    errors: Annotated[list[str], operator.add]
    fatal: bool
    artifacts: dict[str, str]


@dataclass
class Runtime:
    settings: Settings
    router: ModelRouter
    session: RepoSession
    started: float = field(default_factory=time.monotonic)
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    tool_log: list[ToolRecord] = field(default_factory=list)

    def elapsed_s(self) -> float:
        return time.monotonic() - self.started

    def past_deadline(self) -> bool:
        return self.elapsed_s() > self.settings.limits.execution_deadline_s


def step(name: str, agent: str, t0: float, started_at: str, status: str = "ok", detail: Any = None) -> StepRecord:
    return StepRecord(step=name, agent=agent, started_at=started_at, duration_ms=int((time.monotonic() - t0) * 1000),
                      status=status, detail=None if detail is None else str(detail)[:500])


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

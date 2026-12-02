"""Explicit data contracts shared by the gateway, agents, validator and reports.

Agents communicate only through these models (stored in the LangGraph state).
"""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field

Category = Literal["architecture", "security", "maintainability", "production_readiness"]
ALL_CATEGORIES: list[str] = ["architecture", "security", "maintainability", "production_readiness"]
Severity = Literal["critical", "high", "medium", "low", "info"]


class VerificationStatus(str, Enum):
    DETERMINISTIC = "deterministically_verified"  # produced by a deterministic tool
    EVIDENCE_SUPPORTED = "evidence_supported"  # AI assessment; quoted evidence found in the file at the cited lines
    UNVERIFIED = "unverified"  # evidence missing or could not be matched; needs human review


class ExecutionStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"  # artifacts produced, but some steps failed or validation is weak
    FAILED = "FAILED"


# ---------- Request ----------

class AssessmentRequest(BaseModel):
    repo_url: str
    request: str = Field(
        default="Analyze this repository for architecture quality, security risks, maintainability, and production readiness.",
        max_length=2000,
    )
    operation: Literal["repository_assessment"] = "repository_assessment"
    ref: Optional[str] = Field(default=None, max_length=200)
    depth: Literal["quick", "standard"] = "standard"
    categories: Optional[list[Category]] = None
    report_format: Literal["markdown"] = "markdown"
    success_criteria: Optional[str] = Field(default=None, max_length=1000)
    model: Optional[str] = Field(default=None, max_length=64, description="Optional model key from config/models.yaml")


class CallerContext(BaseModel):
    """Who asked, captured by the gateway. Never contains secrets."""
    principal: str = "local"
    source_ip: Optional[str] = None
    request_id: Optional[str] = None
    api_key_id: Optional[str] = None


# ---------- Repository ----------

class RepoRef(BaseModel):
    owner: str
    name: str
    url: str
    ref: Optional[str] = None

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


class RepoFile(BaseModel):
    path: str
    size: int
    content: Optional[str] = None  # None if not fetched / binary
    truncated: bool = False

    def lines(self) -> list[str]:
        return (self.content or "").splitlines()


class RepoSnapshot(BaseModel):
    repo: RepoRef
    commit_sha: str
    default_branch: str
    visibility: Literal["public", "private"]
    auth_mode: Literal["anonymous", "github_app"]
    description: Optional[str] = None
    languages: dict[str, int] = Field(default_factory=dict)
    tree: list[str] = Field(default_factory=list)  # all blob paths at commit_sha
    tree_sizes: dict[str, int] = Field(default_factory=dict)
    tree_truncated: bool = False
    files: dict[str, RepoFile] = Field(default_factory=dict)  # fetched files


# ---------- Agent outputs ----------

class WorkflowPlan(BaseModel):
    """Supervisor's interpretation of the user's request."""
    categories: list[Category] = Field(description="Analysis categories the request asks for.")
    focus: str = Field(description="One or two sentences on what the user cares about most.")
    in_scope: bool = Field(description="False if the request is not a repository assessment.")
    rationale: str = Field(description="Why these categories were chosen.")


class FileSelection(BaseModel):
    paths: list[str] = Field(description="Repository paths worth reading, most important first.")
    reason: str


class TechItem(BaseModel):
    name: str
    kind: Literal["language", "framework", "library", "tool", "infrastructure", "datastore", "other"]
    evidence_path: Optional[str] = None


class ResearchSummary(BaseModel):
    purpose: str = Field(description="What the repository does, per its own documentation.")
    architecture_summary: str
    technologies: list[TechItem]
    structure_notes: str
    documentation_quality: str
    key_paths: list[str] = Field(description="Paths most relevant for analysis.")


class DraftFinding(BaseModel):
    """What the Analysis Agent must return for each finding."""
    category: Category
    severity: Severity
    title: str
    description: str
    file_path: Optional[str] = Field(default=None, description="Repository path the finding is about.")
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    evidence_quote: Optional[str] = Field(
        default=None, description="Exact text copied from the file at those lines (max ~3 lines)."
    )
    recommendation: str


class AnalysisResult(BaseModel):
    """Analysis Agent output: reasoned findings plus the plan the Execution Agent acts on."""
    findings: list[DraftFinding]
    checks_to_run: list[str] = Field(
        default_factory=list,
        description="Deterministic checks the Execution Agent should run, chosen only from the approved list.")
    plan_rationale: str = Field(default="", description="Why these checks were chosen.")
    maintainability_assessment: str
    production_readiness: str
    recommended_improvements: list[str]
    limitations: list[str]


class Finding(BaseModel):
    """Final, validated finding as written to findings.json."""
    id: str
    category: Category
    severity: Severity
    title: str
    description: str
    evidence: Optional[str] = None
    file_path: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    verification_status: VerificationStatus
    verification_note: str
    recommended_action: str
    source: Literal["deterministic_tool", "analysis_agent"]
    tool: Optional[str] = None


# ---------- Evidence / observability ----------

class ModelCall(BaseModel):
    agent: str
    task: str
    model_key: str
    model_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    estimated_cost_usd: float = 0.0
    ok: bool = True
    error: Optional[str] = None


class StepRecord(BaseModel):
    step: str
    agent: str
    started_at: str
    duration_ms: int
    status: Literal["ok", "error", "skipped"]
    detail: Optional[str] = None


class ToolRecord(BaseModel):
    tool: str
    agent: str
    ok: bool
    detail: Optional[str] = None

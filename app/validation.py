"""Execution, validation and feedback: turns agent output into verified, labelled findings.

A successful model response is not a validated result. Each AI finding is checked against the fetched
repository content at the pinned commit; only quotes that are actually present count as evidence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.contracts import DraftFinding, Finding, RepoSnapshot, VerificationStatus
from app.tools.deterministic import CheckFinding

_LINE_PREFIX = re.compile(r"^\s*\d+:\s?", re.M)
_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", _LINE_PREFIX.sub("", text)).strip()


@dataclass
class ValidationReport:
    findings: list[Finding]
    ai_total: int = 0
    ai_supported: int = 0
    deterministic: int = 0
    unverified: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def evidence_ratio(self) -> float:
        return 1.0 if self.ai_total == 0 else round(self.ai_supported / self.ai_total, 3)


def verify_draft(d: DraftFinding, snap: RepoSnapshot) -> tuple[VerificationStatus, str, int | None, int | None]:
    if not d.file_path:
        return VerificationStatus.UNVERIFIED, "No file cited.", None, None
    path = d.file_path.lstrip("./")
    if path not in snap.tree_sizes:
        return VerificationStatus.UNVERIFIED, "Cited file does not exist at the analysed commit.", None, None
    f = snap.files.get(path)
    if not f or not f.content:
        return VerificationStatus.UNVERIFIED, "Cited file exists but was not read, so the claim was not checked.", None, None
    quote = _norm(d.evidence_quote or "")
    if len(quote) < 4:
        return VerificationStatus.UNVERIFIED, "No evidence quote supplied.", d.line_start, d.line_end
    lines = f.lines()
    window = 3
    if d.line_start:
        lo = max(0, d.line_start - 1 - window)
        hi = min(len(lines), (d.line_end or d.line_start) + window)
        if quote in _norm("\n".join(lines[lo:hi])):
            return VerificationStatus.EVIDENCE_SUPPORTED, "Quoted evidence found at the cited lines.", d.line_start, d.line_end
    # search whole file for the first quoted line to correct line numbers
    first = _norm((d.evidence_quote or "").splitlines()[0]) if d.evidence_quote else ""
    if quote in _norm(f.content):
        for no, line in enumerate(lines, 1):
            if first and first in _norm(line):
                span = max(1, len((d.evidence_quote or "").splitlines()))
                return (VerificationStatus.EVIDENCE_SUPPORTED,
                        f"Quoted evidence found in the file; line numbers corrected from {d.line_start} to {no}.",
                        no, no + span - 1)
        return VerificationStatus.EVIDENCE_SUPPORTED, "Quoted evidence found in the file.", None, None
    return VerificationStatus.UNVERIFIED, "Quoted evidence was not found in the cited file.", d.line_start, d.line_end


def validate(drafts: list[DraftFinding], checks: list[CheckFinding], snap: RepoSnapshot, max_findings: int) -> ValidationReport:
    findings: list[Finding] = []
    for c in checks:
        findings.append(Finding(
            id="", category=c.category, severity=c.severity, title=c.title, description=c.description,
            evidence=c.evidence, file_path=c.file_path, line_start=c.line_start, line_end=c.line_end,
            verification_status=VerificationStatus.DETERMINISTIC, verification_note=c.note,
            recommended_action=c.recommendation, source="deterministic_tool", tool=c.check,
        ))
    report = ValidationReport(findings=findings, deterministic=len(checks))
    seen = set()
    for d in drafts[:max_findings]:
        key = (d.title.strip().lower(), d.file_path)
        if key in seen:
            report.notes.append(f"Dropped duplicate finding '{d.title}'.")
            continue
        seen.add(key)
        status, note, ls, le = verify_draft(d, snap)
        report.ai_total += 1
        if status == VerificationStatus.EVIDENCE_SUPPORTED:
            report.ai_supported += 1
        findings.append(Finding(
            id="", category=d.category, severity=d.severity, title=d.title, description=d.description,
            evidence=d.evidence_quote, file_path=d.file_path, line_start=ls, line_end=le,
            verification_status=status, verification_note=note, recommended_action=d.recommendation,
            source="analysis_agent",
        ))
    if len(drafts) > max_findings:
        report.notes.append(f"{len(drafts) - max_findings} findings over the limit of {max_findings} were dropped.")
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    findings.sort(key=lambda f: (order[f.severity], f.category, f.title))
    for i, f in enumerate(findings, 1):
        f.id = f"F-{i:03d}"
    report.unverified = sum(1 for f in findings if f.verification_status == VerificationStatus.UNVERIFIED)
    return report


REQUIRED_REPORT_FIELDS = ["repository", "commit_sha", "architecture_summary", "technologies", "findings",
                          "maintainability_assessment", "production_readiness", "recommended_improvements", "limitations"]


def missing_report_fields(fields: dict) -> list[str]:
    return [k for k in REQUIRED_REPORT_FIELDS if fields.get(k) in (None, "", [])
            and k not in ("findings", "recommended_improvements", "limitations")]

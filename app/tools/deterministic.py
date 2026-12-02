"""Deterministic validation tools run by the Execution Agent.

They only inspect the pinned tree listing and the text already fetched. They never execute repository code.
Each check returns findings whose *facts* are machine-verified (the matched text or the tree absence);
interpretation notes say what a human still has to judge.
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from typing import Callable, Optional

from app.contracts import RepoSnapshot


@dataclass
class CheckFinding:
    check: str
    category: str
    severity: str
    title: str
    description: str
    recommendation: str
    note: str
    file_path: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    evidence: Optional[str] = None


SECRET_PATTERNS = [
    ("AWS access key ID", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "critical"),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"), "critical"),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), "critical"),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), "high"),
    ("Hard-coded credential assignment",
     re.compile(r"(?i)\w*(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)\w*[\"']?\s*[:=]\s*[\"']([^\"'\s]{6,})[\"']"),
     "medium"),
]
PLACEHOLDER = re.compile(r"(?i)(changeme|change_me|example|placeholder|your[_-]|xxx|<.*>|\$\{|\{\{|dummy|test|sample|redacted|\*\*\*)")


def mask(line: str, start: int, end: int) -> str:
    secret = line[start:end]
    shown = secret[:4] if len(secret) > 8 else ""
    return (line[:start] + shown + "*" * 8 + line[end:]).strip()[:200]


def secret_patterns(snap: RepoSnapshot) -> list[CheckFinding]:
    out = []
    for path, f in snap.files.items():
        if not f.content:
            continue
        for no, line in enumerate(f.lines(), 1):
            for label, rx, sev in SECRET_PATTERNS:
                m = rx.search(line)
                if not m:
                    continue
                span = m.span(2) if m.lastindex and m.lastindex >= 2 else m.span()
                value = line[span[0]:span[1]]
                if label.startswith("Hard-coded") and PLACEHOLDER.search(value):
                    continue
                out.append(CheckFinding(
                    check="secret_patterns", category="security", severity=sev,
                    title=f"{label} pattern in {path}",
                    description=f"Line {no} of {path} matches the '{label}' pattern. The value is masked in this report.",
                    recommendation="Confirm whether the value is a real credential; if so rotate it, remove it from git history, and load it from a secret store.",
                    note="Pattern match verified in fetched content. Whether it is a live credential needs human review.",
                    file_path=path, line_start=no, line_end=no, evidence=mask(line, *span),
                ))
                break
    return out


_ENV = re.compile(r"(^|/)\.env(\.[A-Za-z0-9_-]+)?$")


def committed_env_files(snap: RepoSnapshot) -> list[CheckFinding]:
    out = []
    for p in snap.tree:
        if _ENV.search(p) and not re.search(r"(example|sample|template|dist)$", p, re.I):
            out.append(CheckFinding(
                check="committed_env_files", category="security", severity="high",
                title=f"Environment file committed: {p}",
                description=f"{p} is tracked in the repository at this commit. .env files commonly hold secrets.",
                recommendation="Remove it from version control, add it to .gitignore, and commit a .env.example instead.",
                note="Presence verified in the git tree.", file_path=p, evidence=f"tree contains {p}",
            ))
    return out


def _dockerfiles(snap: RepoSnapshot):
    for path, f in snap.files.items():
        base = posixpath.basename(path)
        if f.content and (base == "Dockerfile" or base.startswith("Dockerfile.") or base.endswith(".Dockerfile")):
            yield path, f.lines()


def dockerfile_root_user(snap: RepoSnapshot) -> list[CheckFinding]:
    out = []
    for path, lines in _dockerfiles(snap):
        last_from, user = None, None
        for no, line in enumerate(lines, 1):
            s = line.strip()
            if re.match(r"(?i)^FROM\s", s):
                last_from, user = (no, s), None
            elif re.match(r"(?i)^USER\s", s):
                user = s.split(None, 1)[1].strip()
        if last_from and (user is None or user.split(":")[0] in {"root", "0"}):
            out.append(CheckFinding(
                check="dockerfile_root_user", category="security", severity="medium",
                title=f"Container runs as root ({path})",
                description=f"The final stage of {path} sets no non-root USER, so the process runs as root by default.",
                recommendation="Add a non-root user and a USER instruction in the final stage.",
                note="Verified by parsing the Dockerfile. Base images that set a non-root user themselves are not detected.",
                file_path=path, line_start=last_from[0], line_end=last_from[0], evidence=last_from[1][:200],
            ))
    return out


def dockerfile_latest_tag(snap: RepoSnapshot) -> list[CheckFinding]:
    out = []
    for path, lines in _dockerfiles(snap):
        stages = set()
        for no, line in enumerate(lines, 1):
            m = re.match(r"(?i)^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line)
            if not m:
                continue
            image = m.group(1)
            if m.group(2):
                stages.add(m.group(2).lower())
            if image.lower() in stages or image == "scratch" or "$" in image or "@sha256:" in image:
                continue
            tag = image.rsplit("/", 1)[-1]
            if ":" not in tag or tag.endswith(":latest"):
                out.append(CheckFinding(
                    check="dockerfile_latest_tag", category="production_readiness", severity="low",
                    title=f"Unpinned base image in {path}",
                    description=f"`{image}` has no version tag or uses :latest, so builds are not reproducible.",
                    recommendation="Pin the base image to a version tag or digest.",
                    note="Verified by parsing the FROM instruction.",
                    file_path=path, line_start=no, line_end=no, evidence=line.strip()[:200],
                ))
    return out


def missing_license(snap: RepoSnapshot) -> list[CheckFinding]:
    if any(re.match(r"(?i)^(license|licence|copying)(\.|$)", p) for p in snap.tree):
        return []
    return [CheckFinding(
        check="missing_license", category="production_readiness", severity="low",
        title="No license file at repository root",
        description="No LICENSE, LICENCE or COPYING file exists at the root of the tree.",
        recommendation="Add a license file that states how the code may be used.",
        note="Absence verified in the git tree at the analysed commit.", evidence="no root LICENSE/COPYING in tree",
    )]


def missing_ci(snap: RepoSnapshot) -> list[CheckFinding]:
    ci = [p for p in snap.tree if re.match(r"^\.github/workflows/.+\.ya?ml$", p)
          or p in {".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml", "buildspec.yml"} or p.startswith(".circleci/")]
    if ci:
        return []
    return [CheckFinding(
        check="missing_ci", category="production_readiness", severity="medium",
        title="No CI pipeline definition",
        description="No GitHub Actions workflow, GitLab CI, Jenkinsfile, CircleCI or CodeBuild spec exists in the tree.",
        recommendation="Add CI that builds the project and runs its tests on every push and pull request.",
        note="Absence verified in the git tree. CI configured outside the repository is not visible.",
        evidence="no CI definition paths in tree",
    )]


_TEST = re.compile(r"(^|/)(tests?|spec|__tests__|e2e)/|(_test|\.test|\.spec|Test|Tests|IT)\.[A-Za-z]+$|(^|/)test_[^/]+\.py$")


def missing_tests(snap: RepoSnapshot) -> list[CheckFinding]:
    if any(_TEST.search(p) for p in snap.tree):
        return []
    return [CheckFinding(
        check="missing_tests", category="maintainability", severity="high",
        title="No automated tests found",
        description="No test directories or test-named files exist in the tree.",
        recommendation="Add automated tests for the core behaviour and run them in CI.",
        note="Absence verified by path patterns in the git tree.", evidence="no test paths in tree",
    )]


def lockfile_missing(snap: RepoSnapshot) -> list[CheckFinding]:
    out = []
    tree = set(snap.tree)
    for p in snap.tree:
        if posixpath.basename(p) != "package.json" or "node_modules/" in p:
            continue
        d = posixpath.dirname(p)
        locks = [posixpath.join(d, n) for n in ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb")]
        if not any(lock in tree for lock in locks):
            out.append(CheckFinding(
                check="lockfile_missing", category="maintainability", severity="low",
                title=f"No lockfile next to {p}",
                description=f"{p} has no package-lock.json, yarn.lock, pnpm-lock.yaml or bun.lockb beside it.",
                recommendation="Commit a lockfile so dependency versions are reproducible.",
                note="Absence verified in the git tree.", file_path=p, evidence=f"no lockfile in {d or '/'}",
            ))
    return out


def large_files(snap: RepoSnapshot, limit: int = 5_000_000) -> list[CheckFinding]:
    out = []
    for p, size in snap.tree_sizes.items():
        if size > limit:
            out.append(CheckFinding(
                check="large_files", category="maintainability", severity="low",
                title=f"Large file committed: {p}",
                description=f"{p} is {size / 1_000_000:.1f} MB in the git tree.",
                recommendation="Move large binaries to Git LFS or artifact storage.",
                note="Size taken from the git tree listing.", file_path=p, evidence=f"{p}: {size} bytes",
            ))
    return out


CHECKS: dict[str, Callable[[RepoSnapshot], list[CheckFinding]]] = {
    "secret_patterns": secret_patterns,
    "committed_env_files": committed_env_files,
    "dockerfile_root_user": dockerfile_root_user,
    "dockerfile_latest_tag": dockerfile_latest_tag,
    "missing_license": missing_license,
    "missing_ci": missing_ci,
    "missing_tests": missing_tests,
    "lockfile_missing": lockfile_missing,
    "large_files": large_files,
}

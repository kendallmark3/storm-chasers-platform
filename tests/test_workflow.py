"""End-to-end LangGraph runs with the network edges (GitHub, Bedrock) replaced by recorded/scripted doubles."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from app.contracts import AssessmentRequest, CallerContext, ExecutionStatus
from app.service import run_assessment
from app.storage import ArtifactStore
from helpers import RecordedGitHub, ScriptedChatModel, default_responder, load_dir


def run(settings, github, factory, **req):
    request = AssessmentRequest(repo_url="https://github.com/acme/orders", **req)
    store = ArtifactStore(None, settings.local_runs_dir)
    eid, status, artifacts = run_assessment(request, CallerContext(principal="test"), settings, store=store,
                                            model_factory=factory, github_transport=github)
    return eid, status, artifacts, store


def test_full_workflow_produces_validated_artifacts(settings, github, scripted_factory):
    eid, status, art, store = run(settings, github, scripted_factory)
    assert status == ExecutionStatus.SUCCEEDED, art.get("summary.md")
    assert set(art) == {"report.md", "findings.json", "evidence.json", "summary.md"}
    ev = json.loads(art["evidence.json"])
    assert ev["repository"]["commit_sha"] == github.sha
    assert ev["agents_invoked"] == ["analysis", "execution", "research", "supervisor", "validator"]
    # reference architecture order: Research -> Analysis (plan) -> Execution (act) -> Validate -> Execution (deliver)
    assert [r.split(":")[0] for r in ev["workflow_route"]] == [
        "supervisor -> research", "supervisor -> analysis", "supervisor -> execution", "supervisor -> validate",
        "supervisor -> deliver"]
    assert [s["step"] for s in ev["workflow_steps"]][-2:] == ["validate", "deliver"]
    tools = {t["tool"]: t for t in ev["tools_executed"]}
    assert tools["run_shell_command"]["ok"] is False and "refused" in tools["run_shell_command"]["detail"]
    assert tools["secret_patterns"]["ok"] and tools["committed_env_files"]["ok"]  # always_run baseline
    assert "large_files" not in tools and "dockerfile_latest_tag" not in tools  # not planned, not baseline
    assert {t["tool"] for t in ev["tools_executed"]} >= {"github_load_repository", "github_read_file",
                                                         "repo_retriever", "secret_patterns"}
    assert ev["model_usage"]["input_tokens"] > 0 and ev["model_usage"]["estimated_cost_usd"] > 0
    assert ev["duration_seconds"] >= 0
    findings = json.loads(art["findings.json"])["findings"]
    statuses = {f["verification_status"] for f in findings}
    assert statuses == {"deterministically_verified", "evidence_supported", "unverified"}
    fabricated = [f for f in findings if f["title"] == "Fabricated claim"]
    assert fabricated and fabricated[0]["verification_status"] == "unverified"
    for f in findings:
        assert {"id", "category", "severity", "description", "supporting_evidence", "file", "line_start",
                "verification_status", "recommended_action"} <= set(f)
    report = art["report.md"]
    for heading in ("Architecture summary", "Technology inventory", "Important findings", "Security observations",
                    "Maintainability assessment", "Production readiness", "Recommended improvements",
                    "Limitations and unverified assumptions"):
        assert f"## {heading}" in report or f"### {heading}" in report, heading
    assert github.sha in report
    assert "SuperSecret123" not in report and "SuperSecret123" not in art["findings.json"]
    assert "does/not/exist.txt" not in report  # nonexistent evidence path dropped
    assert json.loads(store.get(eid, "status.json"))["status"] == "SUCCEEDED"


def test_bounded_reanalysis_when_evidence_is_weak(settings, github):
    def responder(name, msgs):
        out = default_responder(name, msgs)
        if name == "AnalysisResult":
            for f in out["findings"]:
                f["evidence_quote"] = "hallucinated text"
        return out
    _, status, art, _ = run(settings, github, lambda s: ScriptedChatModel(responder=responder))
    ev = json.loads(art["evidence.json"])
    assert ev["validation"]["analysis_attempts"] == 2  # one bounded retry, then stop
    assert any("bounded re-analysis" in r for r in ev["workflow_route"])
    assert ev["validation"]["evidence_ratio"] == 0
    assert status == ExecutionStatus.SUCCEEDED  # artifacts honest: every AI finding labelled unverified


def test_model_unavailable_gives_partial_with_deterministic_findings(settings, github):
    factory = lambda s: ScriptedChatModel(responder=default_responder, fail_with="AccessDeniedException")  # noqa
    _, status, art, _ = run(settings, github, factory)
    assert status == ExecutionStatus.PARTIAL
    findings = json.loads(art["findings.json"])["findings"]
    assert findings and all(f["verification_status"] == "deterministically_verified" for f in findings)
    assert "AccessDenied" in art["report.md"]


def test_inaccessible_repo_fails_cleanly(settings, sample_files, scripted_factory):
    private = RecordedGitHub("acme", "orders", sample_files, private=True)
    _, status, art, _ = run(settings, private, scripted_factory)
    assert status == ExecutionStatus.FAILED
    assert "repo_access_denied" in art["report.md"]


def test_rerun_on_other_repo_needs_no_code_change(settings, scripted_factory, sample_files):
    other = RecordedGitHub("someone", "else", {"README.md": b"# Other\nhello world project\n",
                                               "main.go": b"package main\nfunc main() {}\n"}, sha="b" * 40)
    request = AssessmentRequest(repo_url="https://github.com/someone/else", depth="quick", categories=["security"])
    _, status, art = run_assessment(request, CallerContext(), settings, model_factory=scripted_factory,
                                    github_transport=other)
    ev = json.loads(art["evidence.json"])
    assert ev["repository"]["full_name"] == "someone/else" and ev["plan"]["categories"] == ["security"]
    assert ev["limits"]["max_files"] == 15  # quick depth preset applied


MAPSTORY = os.environ.get("MAPSTORY_CLONE", "/home/claude/mapstory")


@pytest.mark.skipif(not Path(MAPSTORY, ".git").exists(), reason="set MAPSTORY_CLONE to a local clone of mapstory")
def test_workflow_on_real_mapstory_content(settings, scripted_factory, tmp_path):
    """Real repository content at its real commit, served through the recorded GitHub transport."""
    sha = subprocess.check_output(["git", "-C", MAPSTORY, "rev-parse", "HEAD"], text=True).strip()
    files = load_dir(Path(MAPSTORY))
    gh = RecordedGitHub("kendallmark3", "mapstory", files, sha=sha, description="MapStory")
    request = AssessmentRequest(repo_url="https://github.com/kendallmark3/mapstory")
    eid, status, art = run_assessment(request, CallerContext(principal="test"), settings,
                                      model_factory=scripted_factory, github_transport=gh)
    out = Path(os.environ.get("MAPSTORY_ARTIFACTS", tmp_path))
    for name, body in art.items():
        (out / name).write_text(body)
    ev = json.loads(art["evidence.json"])
    assert status == ExecutionStatus.SUCCEEDED
    assert ev["repository"]["commit_sha"] == sha
    assert len(ev["repository"]["files_read"]) <= settings.limits.max_files
    assert ev["repository"]["bytes_read"] <= settings.limits.max_total_bytes
    assert "backend/pom.xml" in ev["repository"]["files_read"]


@pytest.mark.live
def test_live_public_repo_with_bedrock(settings):
    """Real GitHub + real Bedrock. Needs AWS credentials with Bedrock access. Run: pytest -m live"""
    repo = os.environ.get("LIVE_REPO", "https://github.com/pallets/itsdangerous")
    _, status, art = run_assessment(AssessmentRequest(repo_url=repo, depth="quick"), CallerContext(principal="live"),
                                    settings)
    ev = json.loads(art["evidence.json"])
    assert status in (ExecutionStatus.SUCCEEDED, ExecutionStatus.PARTIAL), ev["errors"]
    assert ev["model_usage"]["input_tokens"] > 0

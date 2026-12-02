from app.agents.config import REQUIRED_SECTIONS, load_agent, parse_agent_markdown
from app.contracts import DraftFinding, RepoFile, RepoRef, RepoSnapshot, VerificationStatus
from app.tools.deterministic import CHECKS
from app.validation import validate, verify_draft


def snap_from(files: dict[str, bytes]) -> RepoSnapshot:
    s = RepoSnapshot(repo=RepoRef(owner="a", name="b", url="https://github.com/a/b"), commit_sha="f" * 40,
                     default_branch="main", visibility="public", auth_mode="anonymous",
                     tree=list(files), tree_sizes={p: len(b) for p, b in files.items()})
    for p, b in files.items():
        s.files[p] = RepoFile(path=p, size=len(b), content=b.decode())
    return s


def run(name, snap):
    return CHECKS[name](snap)


def test_checks_on_fixture(sample_files):
    s = snap_from(sample_files)
    secrets = run("secret_patterns", s)
    assert len(secrets) == 1 and secrets[0].file_path == "app/settings.py" and secrets[0].line_start == 4
    assert "SuperSecret123" not in secrets[0].evidence  # masked
    assert [f.file_path for f in run("committed_env_files", s)] == [".env"]
    root = run("dockerfile_root_user", s)
    assert root and root[0].line_start == 1
    assert run("dockerfile_latest_tag", s)[0].evidence == "FROM python"
    assert run("missing_license", s) and run("missing_ci", s) and run("missing_tests", s)
    assert run("lockfile_missing", s)[0].file_path == "web/package.json"


def test_checks_negative_cases():
    s = snap_from({
        "LICENSE": b"MIT", ".github/workflows/ci.yml": b"on: push", "tests/test_x.py": b"def test(): pass",
        "Dockerfile": b"FROM python:3.12-slim AS build\nFROM build\nUSER app\n", ".env.example": b"X=",
        "package.json": b"{}", "package-lock.json": b"{}", "cfg.py": b'password = "changeme"\n',
    })
    for name in CHECKS:
        assert run(name, s) == [], name


def test_verify_draft_statuses(sample_files):
    s = snap_from(sample_files)
    ok = DraftFinding(category="security", severity="high", title="SQL built by concatenation", description="d",
                      file_path="app/main.py", line_start=7, line_end=7,
                      evidence_quote='rows = conn.execute("SELECT * FROM orders WHERE id = " + order_id)',
                      recommendation="parameterise")
    assert verify_draft(ok, s)[0] == VerificationStatus.EVIDENCE_SUPPORTED
    moved = ok.model_copy(update={"line_start": 1, "line_end": 1})
    status, note, ls, _ = verify_draft(moved, s)
    assert status == VerificationStatus.EVIDENCE_SUPPORTED and ls == 7 and "corrected" in note
    prefixed = ok.model_copy(update={"evidence_quote": '7: rows = conn.execute("SELECT * FROM orders WHERE id = " + order_id)'})
    assert verify_draft(prefixed, s)[0] == VerificationStatus.EVIDENCE_SUPPORTED
    for bad in (ok.model_copy(update={"evidence_quote": "eval(user_input)"}),
                ok.model_copy(update={"file_path": "nope.py"}),
                ok.model_copy(update={"file_path": None}),
                ok.model_copy(update={"evidence_quote": None})):
        assert verify_draft(bad, s)[0] == VerificationStatus.UNVERIFIED


def test_validate_labels_and_orders(sample_files):
    s = snap_from(sample_files)
    checks = CHECKS["missing_license"](s)
    good = DraftFinding(category="security", severity="critical", title="t", description="d", file_path="app/main.py",
                        line_start=7, line_end=7, evidence_quote="FROM orders WHERE id", recommendation="r")
    bad = good.model_copy(update={"title": "u", "evidence_quote": "made up", "severity": "low"})
    rep = validate([good, bad, good], checks, s, max_findings=10)
    assert [f.id for f in rep.findings] == ["F-001", "F-002", "F-003"]
    assert rep.ai_total == 2 and rep.ai_supported == 1 and rep.deterministic == 1 and rep.unverified == 1
    assert rep.findings[0].severity == "critical"
    assert any("duplicate" in n for n in rep.notes)


def test_agent_configs_complete():
    for name in ("supervisor", "research", "analysis", "execution"):
        cfg = load_agent(name)
        assert set(REQUIRED_SECTIONS) <= set(cfg.sections), name
    assert set(load_agent("execution").meta["checks"]) <= set(CHECKS)
    assert "untrusted" in load_agent("analysis").prompt("analyze").messages[0].prompt.template.lower()


def test_agent_config_rejects_missing_sections():
    import pytest
    with pytest.raises(ValueError, match="missing sections"):
        parse_agent_markdown("---\nname: x\n---\n# X\n## Responsibility\nr\n")


def test_execution_plan_respects_approval_and_baseline():
    from app.agents.execution import approved_checks, plan_checks
    cfg = load_agent("execution")
    assert set(approved_checks(cfg)) == set(CHECKS)
    to_run, refused, _ = plan_checks(cfg, ["missing_ci", "rm_rf_everything", "missing_ci"])
    assert to_run == ["missing_ci", "secret_patterns", "committed_env_files"]
    assert refused == ["rm_rf_everything"]
    all_checks, refused, source = plan_checks(cfg, None)  # analysis failed -> everything approved
    assert set(all_checks) == set(CHECKS) and not refused and "no plan" in source


def test_supervisor_routes_in_reference_order(settings):
    from types import SimpleNamespace
    from app.agents.supervisor import decide
    from app.contracts import WorkflowPlan
    rt = SimpleNamespace(settings=settings, past_deadline=lambda: False)
    plan = WorkflowPlan(categories=["security"], focus="x", in_scope=True, rationale="r")
    state = {"plan": plan}
    assert decide(state, rt)[0] == "research"
    state["research_done"] = True
    assert decide(state, rt)[0] == "analysis"
    state.update(analysis=object(), analysis_attempts=1)
    assert decide(state, rt)[0] == "execution"
    state["checks_done"] = True
    assert decide(state, rt)[0] == "validate"
    state["validation"] = SimpleNamespace(ai_total=2, evidence_ratio=1.0)
    assert decide(state, rt)[0] == "deliver"
    state["validation"] = SimpleNamespace(ai_total=2, evidence_ratio=0.0)
    assert decide(state, rt)[0] == "analysis"  # bounded retry
    state["analysis_attempts"] = 2
    assert decide(state, rt)[0] == "deliver"
    assert decide({"fatal": True}, rt)[0] == "deliver"

"""Private repositories on a laptop: GitHub App id + local .pem, no Secrets Manager, no personal token."""
import json

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.contracts import AssessmentRequest, CallerContext, ExecutionStatus
from app.service import run_assessment
from app.settings import Settings
from helpers import RecordedGitHub


def write_pem(path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                            serialization.NoEncryption()).decode()
    path.write_text(pem)
    return pem


def run(monkeypatch, tmp_path, scripted_factory, sample_files, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    settings = Settings.from_env()
    gh = RecordedGitHub("acme", "private-orders", sample_files, private=True)
    req = AssessmentRequest(repo_url="https://github.com/acme/private-orders", depth="quick")
    eid, status, art = run_assessment(req, CallerContext(principal="local-cli"), settings,
                                      model_factory=scripted_factory, github_transport=gh)
    return settings, eid, status, art


def test_private_repo_with_local_app_key(monkeypatch, tmp_path, scripted_factory, sample_files, settings):
    pem = write_pem(tmp_path / "app.pem")
    _, _, status, art = run(monkeypatch, tmp_path, scripted_factory, sample_files,
                            GITHUB_APP_ID="123456", GITHUB_APP_PRIVATE_KEY_PATH=str(tmp_path / "app.pem"))
    assert status == ExecutionStatus.SUCCEEDED
    ev = json.loads(art["evidence.json"])
    assert ev["repository"]["auth_mode"] == "github_app" and ev["repository"]["visibility"] == "private"
    blob = "".join(art.values())
    assert "PRIVATE KEY" not in blob and pem[100:160] not in blob and "ghs_" not in blob


def test_local_app_config_errors_fail_clearly(monkeypatch, tmp_path, scripted_factory, sample_files, settings):
    s, eid, status, art = run(monkeypatch, tmp_path, scripted_factory, sample_files, GITHUB_APP_ID="123456")
    assert status == ExecutionStatus.FAILED and art == {}
    st = json.loads((s.local_runs_dir / eid / "status.json").read_text())
    assert "GITHUB_APP_PRIVATE_KEY_PATH" in st["errors"][0]

    s, eid, status, _ = run(monkeypatch, tmp_path, scripted_factory, sample_files, GITHUB_APP_ID="1",
                            GITHUB_APP_PRIVATE_KEY_PATH=str(tmp_path / "missing.pem"))
    assert status == ExecutionStatus.FAILED
    assert "not found" in json.loads((s.local_runs_dir / eid / "status.json").read_text())["errors"][0]


def test_private_repo_without_any_app_is_denied(scripted_factory, sample_files, settings, monkeypatch, tmp_path):
    _, _, status, art = run(monkeypatch, tmp_path, scripted_factory, sample_files)
    assert status == ExecutionStatus.FAILED and "repo_access_denied" in art["report.md"]

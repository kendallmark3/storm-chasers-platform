import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import RecordedGitHub, ScriptedChatModel, default_responder, load_dir  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "sample_repo"


def pytest_configure(config):
    config.addinivalue_line("markers", "live: hits real GitHub and Bedrock (opt-in: pytest -m live)")


def pytest_collection_modifyitems(config, items):
    if config.getoption("-m") and "live" in config.getoption("-m"):
        return
    skip = pytest.mark.skip(reason="live test; run with -m live")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def sample_files():
    return load_dir(FIXTURE)


@pytest.fixture
def github(sample_files):
    return RecordedGitHub("acme", "orders", sample_files, sha="0123456789abcdef0123456789abcdef01234567")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for var in ("ARTIFACT_BUCKET", "GITHUB_APP_SECRET_ARN", "GITHUB_APP_ID", "GITHUB_APP_PRIVATE_KEY_PATH",
                "ALLOWED_REPO_OWNERS", "STORM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("STORM_RUNS_DIR", str(tmp_path / "runs"))
    from app.settings import Settings
    return Settings.from_env()


@pytest.fixture
def scripted_factory():
    def factory(spec):
        return ScriptedChatModel(responder=default_responder, model_name=spec.model_id)
    return factory

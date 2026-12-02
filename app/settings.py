"""Runtime settings: environment variables + version-controlled YAML config."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.environ.get("STORM_CONFIG_DIR", ROOT / "config"))


def load_yaml(name: str) -> dict[str, Any]:
    with open(CONFIG_DIR / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass
class Limits:
    max_files: int = 40
    max_file_bytes: int = 60_000
    max_total_bytes: int = 600_000
    max_tree_entries: int = 5_000
    max_total_tokens: int = 200_000
    max_findings: int = 25
    analysis_retries: int = 1
    execution_deadline_s: int = 780
    model_timeout_s: int = 120
    model_max_attempts: int = 2
    http_timeout_s: int = 20
    min_evidence_ratio: float = 0.5  # below this, supervisor requests one bounded re-analysis


@dataclass
class Settings:
    region: str = "us-east-1"
    artifact_bucket: str | None = None
    local_runs_dir: Path = ROOT / "runs"
    worker_function: str | None = None
    allowed_owners: list[str] = field(default_factory=list)  # empty = any owner
    github_app_secret_arn: str | None = None  # deployed: credentials from Secrets Manager
    github_app_id: str | None = None  # local runs: app id + path to the .pem (never committed)
    github_app_private_key_path: str | None = None
    github_api: str = "https://api.github.com"
    github_raw: str = "https://raw.githubusercontent.com"
    default_model_key: str | None = None
    log_level: str = "INFO"
    limits: Limits = field(default_factory=Limits)

    @classmethod
    def from_env(cls) -> "Settings":
        wf = load_yaml("workflow.yaml").get("limits", {})
        limits = Limits(**{k: v for k, v in wf.items() if k in Limits.__dataclass_fields__})
        for name in Limits.__dataclass_fields__:  # env overrides, e.g. STORM_MAX_TOTAL_TOKENS
            env = os.environ.get(f"STORM_{name.upper()}")
            if env is not None:
                typ = type(getattr(limits, name))
                setattr(limits, name, typ(env))
        owners = [o.strip().lower() for o in os.environ.get("ALLOWED_REPO_OWNERS", "").split(",") if o.strip()]
        return cls(
            region=os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "us-east-1")),
            artifact_bucket=os.environ.get("ARTIFACT_BUCKET") or None,
            local_runs_dir=Path(os.environ.get("STORM_RUNS_DIR", ROOT / "runs")),
            worker_function=os.environ.get("WORKER_FUNCTION_NAME") or None,
            allowed_owners=owners,
            github_app_secret_arn=os.environ.get("GITHUB_APP_SECRET_ARN") or None,
            github_app_id=os.environ.get("GITHUB_APP_ID") or None,
            github_app_private_key_path=os.environ.get("GITHUB_APP_PRIVATE_KEY_PATH") or None,
            default_model_key=os.environ.get("STORM_MODEL") or None,
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
            limits=limits,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()

"""Runs one assessment end to end: build runtime, execute the graph, persist artifacts and status."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Optional

import httpx

from app.contracts import AssessmentRequest, CallerContext, ExecutionStatus
from app.github.client import GitHubClient
from app.graph import build_graph
from app.logging_setup import log
from app.models.router import ModelRouter, bedrock_factory, discovered_model_ids
from app.report import overall_status
from app.runtime import Runtime
from app.settings import Settings, load_yaml
from app.storage import ArtifactStore
from app.tools.github_tools import RepoSession


def new_execution_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]


def apply_depth(settings: Settings, depth: str) -> None:
    preset = (load_yaml("workflow.yaml").get("depth") or {}).get(depth) or {}
    for k, v in preset.items():
        if hasattr(settings.limits, k):
            setattr(settings.limits, k, v)


def build_runtime(settings: Settings, model_factory: Optional[Callable] = None,
                  github_transport: Optional[httpx.BaseTransport] = None, model_key: Optional[str] = None) -> Runtime:
    lim = settings.limits
    token_provider = None
    if settings.github_app_secret_arn:
        from app.github.app_auth import load_app_credentials, make_token_provider
        app_id, key = load_app_credentials(settings.github_app_secret_arn, settings.region)
        token_provider = make_token_provider(app_id, key, settings.github_api, transport=github_transport)
    client = GitHubClient(settings.github_api, settings.github_raw, lim.http_timeout_s, transport=github_transport,
                          app_token_provider=token_provider)
    router = ModelRouter(factory=model_factory or bedrock_factory(settings.region, lim.model_timeout_s),
                         max_total_tokens=lim.max_total_tokens, max_attempts=lim.model_max_attempts,
                         default_key=settings.default_model_key, available_ids=discovered_model_ids(),
                         override_key=model_key)
    session = RepoSession(client, lim.max_files, lim.max_file_bytes, lim.max_total_bytes)
    return Runtime(settings=settings, router=router, session=session)


def run_assessment(request: AssessmentRequest, caller: CallerContext, settings: Settings,
                   execution_id: Optional[str] = None, store: Optional[ArtifactStore] = None,
                   model_factory: Optional[Callable] = None,
                   github_transport: Optional[httpx.BaseTransport] = None) -> tuple[str, ExecutionStatus, dict]:
    execution_id = execution_id or new_execution_id()
    store = store or ArtifactStore(settings.artifact_bucket, settings.local_runs_dir, settings.region)
    apply_depth(settings, request.depth)
    store.put_status(execution_id, execution_id=execution_id, status=ExecutionStatus.RUNNING.value,
                     repo_url=request.repo_url, updated_at=datetime.now(timezone.utc).isoformat())
    log.info("execution started", extra={"event": "execution_started", "execution_id": execution_id,
                                         "repo": request.repo_url})
    t0 = time.monotonic()
    try:
        rt = build_runtime(settings, model_factory, github_transport, request.model)
        graph = build_graph(rt)
        final = graph.invoke({"execution_id": execution_id, "request": request, "caller": caller,
                              "plan": None, "analysis_attempts": 0}, config={"recursion_limit": 40})
        status = overall_status(final)
        for name, body in final["artifacts"].items():
            store.put(execution_id, name, body)
        store.put_status(execution_id, status=status.value, duration_seconds=round(time.monotonic() - t0, 1),
                         artifacts=sorted(final["artifacts"]), location=store.location(execution_id),
                         errors=final.get("errors", []), updated_at=datetime.now(timezone.utc).isoformat())
        log.info("execution finished", extra={"event": "execution_finished", "execution_id": execution_id,
                                              "status": status.value, "duration_ms": int((time.monotonic() - t0) * 1000),
                                              "tokens": rt.router.tokens_used})
        rt.session.client.close()
        return execution_id, status, final["artifacts"]
    except Exception as exc:  # noqa: BLE001 - last-resort: record and surface
        log.exception("execution crashed", extra={"event": "execution_crashed", "execution_id": execution_id})
        store.put_status(execution_id, status=ExecutionStatus.FAILED.value, errors=[f"{type(exc).__name__}: {exc}"],
                         updated_at=datetime.now(timezone.utc).isoformat())
        return execution_id, ExecutionStatus.FAILED, {}

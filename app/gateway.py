"""AI Gateway Lambda (behind API Gateway REST API with IAM auth + API key usage plan).

Routes:
  GET  /health                      liveness + configuration sanity
  POST /assessments                 validate, authorize, record metadata, hand off to the worker (async)
  GET  /assessments/{execution_id}  status, plus short-lived download links when finished
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.contracts import AssessmentRequest, CallerContext, ExecutionStatus
from app.github.client import InvalidRepoUrl, parse_repo_url
from app.logging_setup import configure, log
from app.models.router import ModelRouter, discovered_model_ids
from app.service import new_execution_id
from app.settings import Settings
from app.storage import ArtifactStore

VERSION = "0.1.0"
_EID = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{8}$")
ARTIFACTS = ("report.md", "findings.json", "evidence.json", "summary.md")
_lambda = None


def _resp(code: int, body: dict) -> dict:
    return {"statusCode": code, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
            "body": json.dumps(body, default=str)}


def caller_from(event: dict) -> CallerContext:
    ctx = event.get("requestContext") or {}
    ident = ctx.get("identity") or {}
    return CallerContext(principal=ident.get("userArn") or ident.get("caller") or "unknown",
                         source_ip=ident.get("sourceIp"), request_id=ctx.get("requestId"),
                         api_key_id=ident.get("apiKeyId"))


def authorize(req: AssessmentRequest, settings: Settings) -> tuple[bool, str]:
    repo = parse_repo_url(req.repo_url, req.ref)
    if settings.allowed_owners and repo.owner.lower() not in settings.allowed_owners:
        return False, f"repository owner '{repo.owner}' is not in the allowed list for this deployment"
    if req.model:
        router = ModelRouter(factory=lambda s: None, max_total_tokens=1, available_ids=discovered_model_ids())
        if req.model not in router.selectable_keys():
            return False, f"model '{req.model}' is not enabled; choose one of {router.selectable_keys()}"
    return True, "ok"


def submit(event: dict, settings: Settings, store: ArtifactStore, invoke) -> dict:
    try:
        body = json.loads(event.get("body") or "{}")
        req = AssessmentRequest.model_validate(body)
        ok, why = authorize(req, settings)
    except (json.JSONDecodeError, ValidationError) as exc:
        return _resp(400, {"error": "invalid_request", "detail": str(exc)[:500]})
    except InvalidRepoUrl as exc:
        return _resp(400, {"error": "invalid_repo_url", "detail": str(exc)})
    if not ok:
        return _resp(403, {"error": "forbidden", "detail": why})
    caller = caller_from(event)
    eid = new_execution_id()
    store.put_status(eid, execution_id=eid, status=ExecutionStatus.QUEUED.value, repo_url=req.repo_url,
                     principal=caller.principal, request_id=caller.request_id,
                     submitted_at=datetime.now(timezone.utc).isoformat())
    invoke({"execution_id": eid, "request": req.model_dump(), "caller": caller.model_dump()})
    log.info("assessment queued", extra={"event": "queued", "execution_id": eid, "repo": req.repo_url})
    return _resp(202, {"execution_id": eid, "status": "QUEUED", "status_path": f"/assessments/{eid}"})


def status(eid: str, store: ArtifactStore) -> dict:
    if not _EID.match(eid or ""):
        return _resp(400, {"error": "invalid_execution_id"})
    raw = store.get(eid, "status.json")
    if raw is None:
        return _resp(404, {"error": "not_found"})
    st = json.loads(raw)
    if st.get("status") in ("SUCCEEDED", "PARTIAL", "FAILED") and store.bucket:
        st["downloads"] = {
            name: store.s3.generate_presigned_url("get_object", Params={
                "Bucket": store.bucket, "Key": f"executions/{eid}/{name}"}, ExpiresIn=900)
            for name in st.get("artifacts", ARTIFACTS)}
        st["summary"] = store.get(eid, "summary.md")
    return _resp(200, st)


def handler(event: dict, context: Any = None, *, settings: Settings | None = None, store: ArtifactStore | None = None,
            invoke=None) -> dict:
    settings = settings or Settings.from_env()
    configure(settings.log_level)
    store = store or ArtifactStore(settings.artifact_bucket, settings.local_runs_dir, settings.region)
    method, path = event.get("httpMethod", "GET"), event.get("resource") or event.get("path", "/")
    if invoke is None:
        invoke = _async_invoke(settings)
    try:
        if method == "GET" and path == "/health":
            return _resp(200, {"status": "ok", "version": VERSION, "bucket": bool(settings.artifact_bucket),
                               "worker": bool(settings.worker_function),
                               "github_app": bool(settings.github_app_secret_arn)})
        if method == "POST" and path == "/assessments":
            return submit(event, settings, store, invoke)
        if method == "GET" and path == "/assessments/{execution_id}":
            return status((event.get("pathParameters") or {}).get("execution_id", ""), store)
        return _resp(404, {"error": "route_not_found"})
    except Exception:  # noqa: BLE001
        log.exception("gateway error", extra={"event": "gateway_error"})
        return _resp(500, {"error": "internal_error"})


def _async_invoke(settings: Settings):
    def invoke(payload: dict) -> None:
        global _lambda
        if _lambda is None:
            import boto3
            _lambda = boto3.client("lambda", region_name=settings.region)
        _lambda.invoke(FunctionName=settings.worker_function, InvocationType="Event",
                       Payload=json.dumps(payload).encode())
    return invoke

"""Command line: local runs, calls to the deployed API (SigV4-signed), result download, model discovery.

  python -m app.cli run      --repo URL [--request ...] [--ref R] [--depth quick] [--model KEY]
  python -m app.cli submit   --api URL --api-key KEY --repo URL [...]   (deployed; prints execution id)
  python -m app.cli status   --api URL --api-key KEY --id EID [--wait] [--download DIR]
  python -m app.cli health   --api URL --api-key KEY
  python -m app.cli discover-models [--region R] [--probe]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from app.contracts import AssessmentRequest, CallerContext


def _request(args) -> AssessmentRequest:
    data = {"repo_url": args.repo, "depth": args.depth, "ref": args.ref, "model": args.model}
    if args.request:
        data["request"] = args.request
    if args.categories:
        data["categories"] = args.categories.split(",")
    return AssessmentRequest.model_validate({k: v for k, v in data.items() if v is not None})


def _signed(method: str, url: str, api_key: str, region: str, body: dict | None = None) -> tuple[int, dict]:
    import boto3
    import httpx
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    data = json.dumps(body).encode() if body is not None else None
    headers = {"x-api-key": api_key, "Content-Type": "application/json"}
    aws = AWSRequest(method=method, url=url, data=data, headers=headers)
    SigV4Auth(boto3.Session().get_credentials(), "execute-api", region).add_auth(aws)
    resp = httpx.request(method, url, content=data, headers=dict(aws.headers.items()), timeout=30)
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, {"raw": resp.text}


def cmd_run(args) -> int:
    from app.logging_setup import configure
    from app.service import run_assessment
    from app.settings import Settings

    settings = Settings.from_env()
    configure("WARNING" if not args.verbose else "INFO")
    eid, status, art = run_assessment(_request(args), CallerContext(principal="local-cli"), settings)
    if not art:  # crashed before any artifact (e.g. configuration error): show the recorded status
        status_file = settings.local_runs_dir / eid / "status.json"
        print(status_file.read_text() if status_file.exists() else f"{eid}: {status.value}")
        return 1
    print(art.get("summary.md", ""))
    print(f"\nArtifacts: {settings.local_runs_dir / eid}")
    return 0 if status.value in ("SUCCEEDED", "PARTIAL") else 1


def cmd_submit(args) -> int:
    code, body = _signed("POST", args.api.rstrip("/") + "/assessments", args.api_key, args.region,
                         _request(args).model_dump(exclude_none=True))
    print(json.dumps(body, indent=2))
    return 0 if code == 202 else 1


def cmd_status(args) -> int:
    url = f"{args.api.rstrip('/')}/assessments/{args.id}"
    deadline = time.time() + args.timeout
    while True:
        code, body = _signed("GET", url, args.api_key, args.region)
        if code != 200 or body.get("status") not in ("QUEUED", "RUNNING") or not args.wait or time.time() > deadline:
            break
        print(f"... {body.get('status')}", file=sys.stderr)
        time.sleep(10)
    if args.download and body.get("downloads"):
        import httpx
        out = Path(args.download) / args.id
        out.mkdir(parents=True, exist_ok=True)
        for name, link in body["downloads"].items():
            (out / name).write_bytes(httpx.get(link, timeout=30).content)
        print(f"Downloaded to {out}", file=sys.stderr)
    print(body.pop("summary", None) or "")
    body.pop("downloads", None)
    print(json.dumps(body, indent=2))
    return 0 if code == 200 else 1


def cmd_health(args) -> int:
    code, body = _signed("GET", args.api.rstrip("/") + "/health", args.api_key, args.region)
    print(json.dumps(body, indent=2))
    return 0 if code == 200 and body.get("status") == "ok" else 1


def cmd_discover(args) -> int:
    """List Bedrock models/profiles for the region; with --probe, prove access with a 1-token Converse call."""
    import boto3

    from app.models.router import load_catalogue
    from app.settings import CONFIG_DIR

    bedrock = boto3.client("bedrock", region_name=args.region)
    runtime = boto3.client("bedrock-runtime", region_name=args.region)
    listed = {m["modelId"] for m in bedrock.list_foundation_models()["modelSummaries"]
              if m.get("modelLifecycle", {}).get("status") == "ACTIVE"}
    try:
        listed |= {p["inferenceProfileId"] for p in bedrock.list_inference_profiles()["inferenceProfileSummaries"]}
    except Exception as exc:  # noqa: BLE001
        print(f"list_inference_profiles failed: {exc}", file=sys.stderr)
    _, specs, _ = load_catalogue()
    available, report = [], {}
    for key, spec in specs.items():
        state = "listed" if spec.model_id in listed else "not listed"
        if spec.model_id in listed and args.probe:
            try:
                runtime.converse(modelId=spec.model_id, messages=[{"role": "user", "content": [{"text": "ok"}]}],
                                 inferenceConfig={"maxTokens": 1})
                state = "invocable"
            except Exception as exc:  # noqa: BLE001
                state = f"not invocable: {type(exc).__name__}"
        if state == "invocable" or (state == "listed" and not args.probe):
            available.append(spec.model_id)
        report[key] = {"model_id": spec.model_id, "state": state, "enabled_in_config": spec.enabled}
    out = {"region": args.region, "probed": args.probe, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "available": available, "models": report}
    (CONFIG_DIR / "available-models.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="storm")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_req(sp):
        sp.add_argument("--repo", required=True)
        sp.add_argument("--request")
        sp.add_argument("--ref")
        sp.add_argument("--depth", default="standard", choices=["quick", "standard"])
        sp.add_argument("--categories", help="comma list: architecture,security,maintainability,production_readiness")
        sp.add_argument("--model", help="model key from config/models.yaml")

    def add_api(sp):
        sp.add_argument("--api", required=True)
        sp.add_argument("--api-key", required=True)
        sp.add_argument("--region", default="us-east-1")

    r = sub.add_parser("run"); add_req(r); r.add_argument("--verbose", action="store_true"); r.set_defaults(fn=cmd_run)
    s = sub.add_parser("submit"); add_req(s); add_api(s); s.set_defaults(fn=cmd_submit)
    st = sub.add_parser("status"); add_api(st); st.add_argument("--id", required=True)
    st.add_argument("--wait", action="store_true"); st.add_argument("--timeout", type=int, default=900)
    st.add_argument("--download"); st.set_defaults(fn=cmd_status)
    h = sub.add_parser("health"); add_api(h); h.set_defaults(fn=cmd_health)
    d = sub.add_parser("discover-models"); d.add_argument("--region", default="us-east-1")
    d.add_argument("--probe", action="store_true"); d.set_defaults(fn=cmd_discover)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

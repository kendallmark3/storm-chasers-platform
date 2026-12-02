"""GitHub App installation-token minting (read-only, single-repository scope).

Secret (AWS Secrets Manager, JSON): {"app_id": "123456", "private_key": "-----BEGIN RSA PRIVATE KEY-----..."}
The private key never leaves this process and is never logged.
"""
from __future__ import annotations

import json
import time
from typing import Callable, Optional

import httpx
import jwt


def load_app_credentials(secret_arn: str, region: str) -> tuple[str, str]:
    import boto3

    raw = boto3.client("secretsmanager", region_name=region).get_secret_value(SecretId=secret_arn)["SecretString"]
    data = json.loads(raw)
    return str(data["app_id"]), data["private_key"]


def app_jwt(app_id: str, private_key: str, now: Optional[int] = None) -> str:
    now = int(now or time.time())
    return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": app_id}, private_key, algorithm="RS256")


def make_token_provider(
    app_id: str,
    private_key: str,
    api_base: str = "https://api.github.com",
    transport: Optional[httpx.BaseTransport] = None,
) -> Callable[[str, str], Optional[str]]:
    def provider(owner: str, repo: str) -> Optional[str]:
        headers = {
            "Authorization": f"Bearer {app_jwt(app_id, private_key)}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "storm-chasers-platform",
        }
        with httpx.Client(timeout=20, transport=transport) as http:
            inst = http.get(f"{api_base}/repos/{owner}/{repo}/installation", headers=headers)
            if inst.status_code == 404:
                return None
            inst.raise_for_status()
            resp = http.post(
                f"{api_base}/app/installations/{inst.json()['id']}/access_tokens",
                headers=headers,
                json={"repositories": [repo], "permissions": {"contents": "read", "metadata": "read"}},
            )
            resp.raise_for_status()
            return resp.json()["token"]

    return provider

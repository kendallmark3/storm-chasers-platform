"""Read-only GitHub access.

* Public repositories: anonymous REST calls; file bodies from raw.githubusercontent.com
  (not counted against the 60 req/h anonymous API limit).
* Private repositories: GitHub App installation token, scoped to the single repository with
  contents:read + metadata:read. App credentials come from Secrets Manager. No PATs.
"""
from __future__ import annotations

import re
import time
from typing import Callable, Optional
from urllib.parse import quote

import httpx

from app.contracts import RepoFile, RepoRef, RepoSnapshot

_URL = re.compile(
    r"^https://github\.com/(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<name>[A-Za-z0-9._-]{1,100}?)"
    r"(?:\.git)?(?:/tree/(?P<ref>[^\s?#]+))?/?$"
)
_REF = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")

BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".pdf", ".zip", ".gz", ".tgz", ".jar", ".war",
    ".class", ".so", ".dylib", ".dll", ".exe", ".bin", ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".mp4",
    ".mov", ".svgz", ".pyc", ".parquet", ".db", ".sqlite", ".keystore", ".p12",
}


class GitHubError(Exception):
    code = "github_error"


class InvalidRepoUrl(GitHubError):
    code = "invalid_repo_url"


class RepoAccessDenied(GitHubError):
    code = "repo_access_denied"


class RepoNotFound(GitHubError):
    code = "repo_not_found"


class GitHubRateLimited(GitHubError):
    code = "github_rate_limited"


def parse_repo_url(url: str, ref: Optional[str] = None) -> RepoRef:
    url = (url or "").strip()
    m = _URL.match(url)
    if not m:
        raise InvalidRepoUrl("Repository URL must look like https://github.com/<owner>/<repo>")
    if m.group("name") in {".", ".."}:
        raise InvalidRepoUrl("Invalid repository name")
    ref = ref or m.group("ref")
    if ref is not None and (not _REF.match(ref) or ".." in ref):
        raise InvalidRepoUrl("Invalid ref")
    owner, name = m.group("owner"), m.group("name")
    return RepoRef(owner=owner, name=name, url=f"https://github.com/{owner}/{name}", ref=ref)


def is_probably_binary(path: str) -> bool:
    lower = path.lower()
    return any(lower.endswith(ext) for ext in BINARY_EXT)


class GitHubClient:
    def __init__(
        self,
        api_base: str = "https://api.github.com",
        raw_base: str = "https://raw.githubusercontent.com",
        timeout_s: float = 20,
        transport: Optional[httpx.BaseTransport] = None,
        app_token_provider: Optional[Callable[[str, str], Optional[str]]] = None,
    ):
        self.api_base = api_base.rstrip("/")
        self.raw_base = raw_base.rstrip("/")
        self._http = httpx.Client(
            timeout=timeout_s,
            transport=transport,
            follow_redirects=True,
            headers={"User-Agent": "storm-chasers-platform", "X-GitHub-Api-Version": "2022-11-28"},
        )
        self._app_token_provider = app_token_provider  # (owner, repo) -> installation token | None
        self._token: Optional[str] = None
        self.request_count = 0

    # -- low level --------------------------------------------------------
    def _get(self, url: str, accept: str = "application/vnd.github+json") -> httpx.Response:
        headers = {"Accept": accept}
        if self._token and url.startswith(self.api_base):
            headers["Authorization"] = f"Bearer {self._token}"
        for attempt in range(2):  # bounded retry on 5xx only
            self.request_count += 1
            resp = self._http.get(url, headers=headers)
            if resp.status_code < 500:
                break
            time.sleep(0.5 * (attempt + 1))
        if resp.status_code in (403, 429) and resp.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubRateLimited("GitHub API rate limit reached; retry later or install the GitHub App")
        return resp

    def _api_json(self, path: str):
        resp = self._get(f"{self.api_base}{path}")
        if resp.status_code == 404:
            raise RepoNotFound(path)
        if resp.status_code in (401, 403):
            raise RepoAccessDenied(f"GitHub refused {path} ({resp.status_code})")
        resp.raise_for_status()
        return resp.json()

    # -- access -----------------------------------------------------------
    def resolve_access(self, repo: RepoRef) -> tuple[dict, str]:
        """Return (repo metadata, auth_mode). Anonymous first; GitHub App for private repos."""
        try:
            return self._api_json(f"/repos/{repo.owner}/{repo.name}"), "anonymous"
        except (RepoNotFound, RepoAccessDenied):
            pass
        if not self._app_token_provider:
            raise RepoAccessDenied(
                f"{repo.full_name} is not public and no GitHub App is configured. "
                "Install the platform's GitHub App on the repository or analyse a public repository."
            )
        token = self._app_token_provider(repo.owner, repo.name)
        if not token:
            raise RepoAccessDenied(f"The GitHub App is not installed on {repo.full_name}.")
        self._token = token
        try:
            return self._api_json(f"/repos/{repo.owner}/{repo.name}"), "github_app"
        except RepoNotFound as exc:
            raise RepoAccessDenied(f"GitHub App token cannot read {repo.full_name}") from exc

    # -- snapshot ---------------------------------------------------------
    def snapshot(self, repo: RepoRef, max_tree_entries: int = 5000) -> RepoSnapshot:
        meta, auth_mode = self.resolve_access(repo)
        ref = repo.ref or meta.get("default_branch", "main")
        commit = self._api_json(f"/repos/{repo.owner}/{repo.name}/commits/{quote(ref, safe='')}")
        sha = commit["sha"]
        tree = self._api_json(f"/repos/{repo.owner}/{repo.name}/git/trees/{sha}?recursive=1")
        blobs = [e for e in tree.get("tree", []) if e.get("type") == "blob"]
        truncated = bool(tree.get("truncated")) or len(blobs) > max_tree_entries
        blobs = blobs[:max_tree_entries]
        try:
            languages = self._api_json(f"/repos/{repo.owner}/{repo.name}/languages")
        except GitHubError:
            languages = {}
        return RepoSnapshot(
            repo=repo,
            commit_sha=sha,
            default_branch=meta.get("default_branch", "main"),
            visibility="private" if meta.get("private") else "public",
            auth_mode=auth_mode,
            description=meta.get("description"),
            languages=languages,
            tree=[b["path"] for b in blobs],
            tree_sizes={b["path"]: int(b.get("size", 0)) for b in blobs},
            tree_truncated=truncated,
        )

    def read_file(self, snap: RepoSnapshot, path: str, max_bytes: int) -> RepoFile:
        if path not in snap.tree_sizes:
            raise RepoNotFound(f"{path} is not in the tree at {snap.commit_sha[:12]}")
        size = snap.tree_sizes[path]
        if is_probably_binary(path):
            return RepoFile(path=path, size=size, content=None)
        repo = snap.repo
        if snap.auth_mode == "anonymous":
            url = f"{self.raw_base}/{repo.owner}/{repo.name}/{snap.commit_sha}/{quote(path)}"
            resp = self._get(url, accept="*/*")
        else:
            url = f"{self.api_base}/repos/{repo.owner}/{repo.name}/contents/{quote(path)}?ref={snap.commit_sha}"
            resp = self._get(url, accept="application/vnd.github.raw+json")
        if resp.status_code == 404:
            raise RepoNotFound(path)
        resp.raise_for_status()
        data = resp.content
        if b"\x00" in data[:8000]:
            return RepoFile(path=path, size=size, content=None)
        truncated = len(data) > max_bytes
        text = data[:max_bytes].decode("utf-8", errors="replace")
        return RepoFile(path=path, size=size, content=text, truncated=truncated)

    def close(self) -> None:
        self._http.close()
